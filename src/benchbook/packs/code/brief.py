"""The code pack's brief (spec §8 P0): what an implementer needs before touching a module, within the token budget.

`benchbook brief --tags mod:media` (MCP benchbook_brief(tags=[...])) shows, for the given tags:

1. Discarded approaches: observation claims tagged `discarded` (checks/failures.py) of the pieces in scope, with their
   signature, approach and first attempt, most recently failed first; a signature that failed on GROUP_PIECES pieces
   or more is one line naming them (group_discarded).
2. Open out-of-scope findings: observations tagged `out-of-scope` still `proposed` or `inconclusive` (code/findings.py),
   matched by tag or, for a `file:<prefix>` tag, by path prefix; most reported first.
3. Occupied paths: live piece intents (v_inflight) with their tags and spec.paths (code/pieces.py).
4. The last verified commit of each piece in scope, most recent first.
5. Completions a re-run looked at and nobody decided (shown only when there is one): the re-run passed but the commit
   weakened tests or changed [checks] (a person decides), it failed (refutes), or runs disagree (inconclusive).
   Reported or re-run in the last RECENT_DAYS days; older ones are one line with their number.
6. Completions reported and never re-run, or whose re-run ended in an environment error (the line says why);
   older ones are counted the same way.
7. The lead's plan (code/plan.py; shown only when there is one, and not to a worker): what needs the lead first. It
   is the first section, so the budget trims it last, and it is not scoped: the lead's next piece is seldom on this
   branch.

Scope: a tag matches records carrying it exactly (`mod:media`, `piece:x`); `file:src/app/media/` matches by prefix,
both the `file:` tags of findings and the paths pieces occupy. A piece is in scope when one of its tasks (benchbook
piece start) carries a matching tag or occupies a matching path; discarded approaches and verified commits are found
through their piece, and a discarded-approach claim also through its own mod: tags. Without tags the brief covers
the whole project.

Deterministic given (ledger state, tags, now). Sections are trimmed bottom-up, item by item, to the budget, and each
says how many items it left out; the header and the footer always stay.
"""
from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from ...core.brief import Section, age
from ...core.ids import short
from ...core.tokens import estimate_tokens
from ...errors import ValidationFailed

if TYPE_CHECKING:
    from ...core.ledger import Ledger

FOOTER = ("\nDetails: benchbook get <id> (one record, at most 400 tokens). Name your approach when you run a check "
          "(benchbook check run <check> --approach NAME, or BENCHBOOK_APPROACH): a failure seen before is named in the "
          "run's output.\n")
# pack.toml [brief] overrides
LIMITS = {"plan": 8, "discarded": 8, "findings": 8, "occupied": 8, "verified": 8, "rerun": 8, "reported": 8}
GIT_TIMEOUT = 2.0  # seconds per git call of the validity check (T10)
NOT_IN_CHECKOUT = "commit not in this checkout"
NOT_MERGED = "not merged into this branch"
NOT_IN_HEAD = (NOT_IN_CHECKOUT, NOT_MERGED)  # marks that say nothing about what changed since the commit
# HEAD has the commit's own patches under other commits (Patches): five of seven pieces a field lead had cherry-picked
# onto the integration branch read NOT_MERGED.
PICKED = "merged (cherry-pick)"
MERGED = "merged into HEAD"  # an undecided completion whose commit is in HEAD's history
PATCH_TIMEOUT = GIT_TIMEOUT  # seconds that all patch comparisons of one brief share (Patches)
# A verified piece whose files are the same at HEAD. Without it the third boundary pilot's lead read an unmarked line
# as "HEAD moved, so the verification no longer applies".
UNCHANGED = "applies at HEAD"
_TEST_FILE = re.compile(r"([\w./-]+?)::")
# Undecided completions older than this are counted on one line. Nothing closes one whose piece was merged. With a
# checkout, a merged pass (MergedPasses) is counted on one line instead of listed (fold_merged): a field brief's eight
# undecided lines were all merged, and nobody decides a merged piece. A squash or a review fix changes the patch as
# well, so such a merge is not recognised and its line stays.
RECENT_DAYS = 3
FETCH = 200  # rows read per section; the section's total counts all of them
# Pieces whose discarded approaches share one failure signature that the brief lists as one line: 14 field pieces that
# never touched the media module failed one media test while the object storage was down, and filled the section.
GROUP_PIECES = 3
# A JUnit part with this many other failing tests, all of one exception type (`, all <type>`), is grouped by its check
# and that type, not its exact text (group_key): a shared temporary database dropped under each run failed 40 to 64
# tests with OperationalError, a different count each time, so every run had its own signature and kept its own line.
# A part without `, all` (several types, or recorded before the signature said so) keeps its exact text.
GROUP_MIN_MORE = 10
_MANY = re.compile(r"(?P<check>[^:]+):.+:(?P<type>[^:\s]+) \+(?P<more>\d+) more(?:, all (?P<all>[^:\s#]+))? #[0-9a-f]+")
_ONE = re.compile(r"(?P<check>[^:]+):.+::.+:(?P<type>[A-Za-z_][\w.$]*)")  # one JUnit test: check:class::name:type
# An assertion is the test's own verdict, not the environment's: such a type keeps its exact signature however many
# tests failed, so unrelated regressions are never one "environment suspected" line (JUnit's "failed" when it names no
# type, AssertionError, AssertionFailedError, ComparisonFailure, ...).
_ASSERTION_TYPE = re.compile(r"assert|^failed$|failure|comparison", re.IGNORECASE)
FILE_TAG = "file:"
PIECE_TAG = "piece:"
# A finding's file counts as changed since by commits dated this long after the finding: the commit the reporting
# piece made just before it, or a clock that steps (a minute on WSL), is no change since.
FINDING_MARGIN = timedelta(minutes=5)
# How far before a finding git still walks for its file's changes (changed_after): a commit dated up to this much before
# its parent does not hide the commits behind it.
DATE_SLACK = timedelta(days=1)


@dataclass(frozen=True)
class Scope:
    exact: tuple[str, ...]  # tags matched as they are
    prefixes: tuple[str, ...]  # file:<prefix> tags, without "file:"

    @classmethod
    def of(cls, tags: Sequence[str] | None) -> Scope:
        tags = [t.strip() for t in tags or [] if t and t.strip()]
        return cls(tuple(dict.fromkeys(t for t in tags if not t.startswith(FILE_TAG))),
                   tuple(dict.fromkeys(t[len(FILE_TAG):] for t in tags if t.startswith(FILE_TAG))))

    @property
    def everything(self) -> bool:
        return not self.exact and not self.prefixes

    def label(self) -> str:
        return ", ".join([*self.exact, *(FILE_TAG + p for p in self.prefixes)]) or "the whole project (no --tags)"

    def params(self, project: str, n: int) -> dict[str, Any]:
        like = [_like(p) + "%" for p in self.prefixes]
        return {"p": project, "all": self.everything, "t": list(self.exact), "plikes": like,
                "flikes": [_like(FILE_TAG) + x for x in like], "n": n}


def _like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_PATHS = ("jsonb_array_elements_text(CASE WHEN jsonb_typeof({0}.spec -> 'paths') = 'array' THEN {0}.spec -> 'paths'"
          " ELSE '[]'::jsonb END)")
# Pieces in scope: one of their tasks carries a matching tag or occupies a matching path.
PIECES = f"""
pieces AS (
  SELECT DISTINCT t.spec ->> 'piece' AS piece FROM benchbook.tasks t
  WHERE t.project_id = %(p)s AND 'piece' = ANY(t.tags) AND t.spec ? 'piece'
    AND (t.tags && %(t)s::text[]
         OR EXISTS (SELECT 1 FROM {_PATHS.format('t')} AS x(path) WHERE x.path LIKE ANY(%(plikes)s::text[])))
)"""
DISCARDED = f"""
WITH {PIECES}
SELECT s.id, s.tags, s.n_support, c.payload, count(*) OVER () AS total,
       (SELECT max(l.created_at) FROM benchbook.links l
        WHERE l.project_id = s.project_id AND l.dst_id = s.id AND l.relation = 'supports') AS last_at,
       (SELECT jsonb_build_object('checks', e.metrics -> 'checks', 'base_attribution', e.metrics -> 'base_attribution')
        FROM benchbook.links l JOIN benchbook.experiments_valid e ON e.project_id = l.project_id AND e.id = l.src_id
        WHERE l.project_id = s.project_id AND l.dst_id = s.id AND l.relation = 'supports' AND l.src_type = 'experiment'
        ORDER BY e.created_at DESC, e.id DESC LIMIT 1) AS last_run
FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.project_id = s.project_id AND c.id = s.id
WHERE s.project_id = %(p)s AND s.kind = 'observation' AND 'discarded' = ANY(s.tags) AND s.n_support > 0
  AND s.status NOT IN ('refuted', 'retracted', 'superseded')
  AND (%(all)s OR s.tags && %(t)s::text[] OR c.payload ->> 'piece' IN (SELECT piece FROM pieces)
       OR EXISTS (SELECT 1 FROM unnest(s.tags) AS x(tag) WHERE x.tag LIKE ANY(%(flikes)s::text[])))
ORDER BY last_at DESC NULLS LAST, s.created_at DESC, s.id
LIMIT %(n)s"""
FINDINGS = """
SELECT s.id, s.statement, s.tags, s.n_support, s.created_at, count(*) OVER () AS total,
       coalesce((c.payload -> 'source') ? 'noted_by', false) AS noted
FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.project_id = s.project_id AND c.id = s.id
WHERE s.project_id = %(p)s AND s.kind = 'observation' AND 'out-of-scope' = ANY(s.tags)
  AND s.status IN ('proposed', 'inconclusive')
  AND (%(all)s OR s.tags && %(t)s::text[]
       OR EXISTS (SELECT 1 FROM unnest(s.tags) AS x(tag) WHERE x.tag LIKE ANY(%(flikes)s::text[]))
       OR (cardinality(%(flikes)s::text[]) > 0 AND EXISTS (
           SELECT 1 FROM benchbook.links l JOIN benchbook.sources src ON src.id = l.src_id
           CROSS JOIN LATERAL unnest(string_to_array(src.locator, chr(10))) AS x(tag)
           WHERE l.project_id = s.project_id AND src.project_id = s.project_id AND l.dst_id = s.id
             AND l.src_type = 'source' AND l.dst_type = 'claim' AND l.relation = 'supports'
             AND starts_with(src.uri, 'subagent-report:sha256:') AND x.tag LIKE ANY(%(flikes)s::text[]))))
ORDER BY s.n_support DESC, s.created_at DESC, s.id
LIMIT %(n)s"""
# All open findings of the project, as `benchbook status` counts them (code/status.py COUNTS): a scoped brief's title
# says how many it left out, since the field saw "78 open" in status and "2 of 41" in the brief and could tell neither.
FINDINGS_IN_PROJECT = """
SELECT count(*) AS n FROM benchbook.v_claim_status
WHERE project_id = %(p)s AND kind = 'observation' AND 'out-of-scope' = ANY(tags)
  AND status IN ('proposed', 'inconclusive')"""
OCCUPIED = f"""
SELECT f.id, f.agent, f.tags, f.spec, f.lease_left_s, count(*) OVER () AS total
FROM benchbook.v_inflight f
WHERE f.project_id = %(p)s AND f.is_intent AND 'piece' = ANY(f.tags)
  AND (%(all)s OR f.tags && %(t)s::text[]
       OR EXISTS (SELECT 1 FROM {_PATHS.format('f')} AS x(path) WHERE x.path LIKE ANY(%(plikes)s::text[])))
ORDER BY f.created_at, f.id
LIMIT %(n)s"""
_COMPLETION_SCOPE = """(%(all)s OR c.payload ->> 'piece' IN (SELECT piece FROM pieces) OR c.tags && %(t)s::text[]
         OR EXISTS (SELECT 1 FROM unnest(c.tags) AS x(tag) WHERE x.tag LIKE ANY(%(flikes)s::text[])))"""
# Completions reported and never judged (T10): no supporting and no refuting evidence, not decided. A re-run that could
# not judge the commit (an environment error) leaves no link (checks/verify.py), so without error_at the line would read
# as if nothing had run. An error stands until each check it left unjudged (none ran, or it failed as at the merge-base)
# has a result in a later check verify run of the commit under the same definition: a pass of another check, or another
# experiment with the piece's name, says nothing about it. A later run that finished every check it declares clears the
# error whatever the definitions (judged_at): the fix may have been a longer timeout, another command or another name.
# Only check verify records checks_declared without via. A run from before check_definitions matches no partial run.
# The runs are read once, not per completion: the brief runs in every session.
REPORTED = f"""
WITH {PIECES}, verifies AS MATERIALIZED (
  SELECT id, config ->> 'piece' AS piece, code_ref, created_at, notes, run_status, metrics
  FROM benchbook.experiments_valid
  WHERE project_id = %(p)s AND metrics ->> 'via' IS NULL AND config ? 'piece'
    AND jsonb_typeof(metrics -> 'checks_declared') = 'array' AND jsonb_typeof(metrics -> 'checks') = 'object'
    AND (run_status = 'ok' OR run_status = 'error' AND metrics -> 'environment' = 'true'::jsonb)
), runs AS (
  SELECT *, max(created_at) FILTER (
              WHERE run_status = 'ok' AND metrics -> 'checks_declared' <> '[]'::jsonb
                AND metrics -> 'checks' ?& ARRAY(SELECT jsonb_array_elements_text(metrics -> 'checks_declared'))
            ) OVER (PARTITION BY piece, code_ref) AS judged_at
  FROM verifies
), results AS (
  SELECT DISTINCT ON (piece, code_ref, name, definition) piece, code_ref, r.name, created_at, notes, id, judged_at,
         coalesce(metrics -> 'check_definitions' ->> r.name, id::text) AS definition,
         run_status = 'error' AND r.status <> 'ok' AS error
  FROM runs CROSS JOIN LATERAL jsonb_each_text(metrics -> 'checks') AS r(name, status)
  ORDER BY piece, code_ref, name, definition, created_at DESC, id
), errors AS MATERIALIZED (
  SELECT DISTINCT ON (piece, code_ref) piece, code_ref, created_at, notes FROM results
  WHERE error AND (judged_at IS NULL OR created_at > judged_at)
  ORDER BY piece, code_ref, created_at DESC, id
), open AS (
  SELECT s.id, c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit, s.created_at,
         r.created_at AS error_at, r.notes AS error_notes, greatest(s.created_at, r.created_at) AS last_at
  FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.project_id = s.project_id AND c.id = s.id
  LEFT JOIN errors r ON r.piece = c.payload ->> 'piece' AND r.code_ref = c.payload ->> 'commit'
  WHERE s.project_id = %(p)s AND s.kind = 'completion' AND s.status = 'proposed' AND s.n_support = 0
    AND s.n_refute = 0 AND {_COMPLETION_SCOPE}
)
SELECT *, last_at >= %(since)s AS recent, count(*) FILTER (WHERE last_at >= %(since)s) OVER () AS total,
       count(*) FILTER (WHERE last_at < %(since)s) OVER () AS older
FROM open ORDER BY last_at DESC, id LIMIT %(n)s"""
# Completions a re-run looked at that nobody decided, one per piece: supporting or refuting evidence, still proposed or
# inconclusive, and no verified completion of the piece reported since. The line shows the newest completion that was
# itself reported or re-run since; a piece without one is only counted. An invalidated run is no re-run here either, as
# in v_claim_status's n_support and n_refute.
RERUN = f"""
WITH {PIECES}, open AS (
  SELECT s.id, s.status, s.n_support, s.n_refute, c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit,
         c.created_at,
         -- the newest valid run that refutes it, as status reads it: an implementer's own run since does not replace it
         (SELECT jsonb_build_object('checks', e.metrics -> 'checks',
                                    'base_attribution', e.metrics -> 'base_attribution')
          FROM benchbook.links l JOIN benchbook.experiments_valid e ON e.project_id = l.project_id AND e.id = l.src_id
          WHERE l.project_id = s.project_id AND l.dst_id = s.id AND l.relation = 'refutes' AND l.src_type = 'experiment'
          ORDER BY e.created_at DESC, e.id DESC LIMIT 1) AS refuted_by,
         (SELECT max(l.created_at) FROM benchbook.links l WHERE l.project_id = s.project_id AND l.dst_id = s.id
            AND l.relation IN ('supports', 'refutes')
            AND NOT (l.src_type = 'experiment' AND EXISTS (
              SELECT 1 FROM benchbook.decisions i WHERE i.project_id = l.project_id AND i.target_id = l.src_id
                AND i.new_status = 'invalidated'))) AS last_at
  FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.project_id = s.project_id AND c.id = s.id
  WHERE s.project_id = %(p)s AND s.kind = 'completion' AND s.status IN ('proposed', 'inconclusive')
    AND (s.n_support > 0 OR s.n_refute > 0) AND c.payload ? 'piece' AND {_COMPLETION_SCOPE}
    AND NOT EXISTS (
      SELECT 1 FROM benchbook.v_claim_status v JOIN benchbook.claims vc ON vc.project_id = v.project_id AND vc.id = v.id
      WHERE v.project_id = s.project_id AND v.kind = 'completion' AND v.status = 'verified'
        AND vc.payload ->> 'piece' = c.payload ->> 'piece' AND vc.created_at >= c.created_at)
), dated AS (
  SELECT DISTINCT ON (piece) *, greatest(created_at, last_at) >= %(since)s AS recent
  FROM open ORDER BY piece, recent DESC, created_at DESC, id
)
SELECT *, count(*) FILTER (WHERE recent) OVER () AS total, count(*) FILTER (WHERE NOT recent) OVER () AS older
FROM dated ORDER BY recent DESC, last_at DESC NULLS LAST, created_at DESC, id LIMIT %(n)s"""
# The finished attempts of the shown re-run completions (ledger._attempts): what the reason on each line says.
RERUN_ATTEMPTS = """
SELECT config ->> 'piece' AS piece, code_ref AS commit, metrics FROM benchbook.experiments_valid
WHERE project_id = %s AND run_status = 'ok' AND config ->> 'piece' = ANY(%s) AND code_ref = ANY(%s)
  AND metrics -> 'worktree_dirty' IS DISTINCT FROM 'true'::jsonb
ORDER BY created_at, id"""
_ENVIRONMENT_NOTE = re.compile(r"; environment: (.*); not counted against the piece", re.S)  # Verification.notes
# The pieces with a completion reported at a commit HEAD contains (merged_commits), for a checkout's brief.
MERGED_PIECES = """
SELECT DISTINCT c.payload ->> 'piece' AS piece FROM benchbook.claims c
WHERE c.project_id = %s AND c.kind = 'completion' AND c.payload ? 'piece' AND c.payload ->> 'commit' = ANY(%s)
ORDER BY 1"""
MERGED_DEPTH = 5000  # commits of HEAD's history read for merged pieces
# The paths a piece occupies (its newest task's spec.paths): what the validity check compares (T10).
PIECE_PATHS = """
SELECT DISTINCT ON (t.spec ->> 'piece') t.spec ->> 'piece' AS piece, t.spec -> 'paths' AS paths
FROM benchbook.tasks t
WHERE t.project_id = %s AND 'piece' = ANY(t.tags) AND t.spec ->> 'piece' = ANY(%s)
ORDER BY t.spec ->> 'piece', t.created_at DESC, t.id"""
VERIFIED = f"""
WITH {PIECES}, last AS (
  SELECT DISTINCT ON (c.payload ->> 'piece') c.payload ->> 'piece' AS piece, c.payload ->> 'commit' AS commit,
         c.payload -> 'paths' AS paths, c.payload -> 'files' AS files, s.last_oracle, s.id, s.decided_at
  FROM benchbook.v_claim_status s JOIN benchbook.claims c ON c.project_id = s.project_id AND c.id = s.id
  WHERE s.project_id = %(p)s AND s.kind = 'completion' AND s.status = 'verified'
    AND NOT s.evidence_invalidated AND {_COMPLETION_SCOPE}
  ORDER BY c.payload ->> 'piece', s.decided_at DESC, s.id
)
SELECT *, count(*) OVER () AS total FROM last ORDER BY decided_at DESC, piece LIMIT %(n)s"""


def changed_scope(repo: Path, base: str | None = None, lg: Ledger | None = None) -> list[str]:
    """The brief's scope for the checkout at repo (T06, `benchbook brief --here` and the boundary hooks): the
    directories the current branch changed since its merge-base with the base ref (as check verify picks it,
    declarations.guard_base_ref: with lg, the base recorded for the piece named like the branch; else [guard] base,
    else origin/main) plus the working tree's changes, as file:<prefix> tags (checks.path_prefixes), and
    piece:<branch>. Empty on the base branch itself, or when the base ref or HEAD cannot be read."""
    from ...checks.declarations import DEFAULT_BASE, PIECE, guard_base_ref
    from ...checks.gitrepo import _git, path_prefixes

    def out(*args: str) -> str:
        return _git(repo, *args, check=False).stdout

    head = out("rev-parse", "--verify", "--quiet", "HEAD").strip()
    branch_ref = out("symbolic-ref", "--quiet", "HEAD").strip()
    branch = branch_ref.removeprefix("refs/heads/")
    piece = branch if lg is not None and head and PIECE.fullmatch(branch) else None
    try:
        exclude: set[str] = set()
        if piece is not None and lg is not None:
            from ...checks.verify import implementers_of

            exclude = implementers_of(lg, piece, head, None)
        ref = guard_base_ref(repo, base, lg, piece, exclude, head or None).ref
    except Exception:  # noqa: BLE001 - an unreadable config.toml or ledger leaves the default base: only a scope
        ref = DEFAULT_BASE
    tip = out("rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}").strip()
    base_ref = out("rev-parse", "--symbolic-full-name", "--verify", "--quiet", "--end-of-options", ref).strip()
    if base_ref.startswith("refs/remotes/"):
        base_ref = "refs/heads/" + base_ref.split("/", 3)[-1]
    if not head or not tip or (branch_ref and branch_ref == base_ref):
        return []
    mb = out("merge-base", head, tip).strip()
    if not mb:
        return []
    untracked = [p for p in out("ls-files", "--others", "--exclude-standard", "-z").split("\0") if p]
    if any("/" not in p for p in untracked):
        # A file at the root that nothing tracked is like (a document, an archive a person dropped there) is not
        # the branch's work: in the field such files put a .docx and a .zip into every session's scope. A new file
        # in a directory, or of a kind the repository tracks, still is: work not yet added belongs to the scope.
        kinds = {_kind(p) for p in out("ls-files", "-z").split("\0") if p}
        untracked = [p for p in untracked if "/" in p or _kind(p) in kinds]
    paths = [*out("diff", "--name-only", "--no-renames", "-z", mb, head).split("\0"),
             *out("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0"), *untracked]
    tags = [FILE_TAG + p for p in path_prefixes(paths)]
    return tags + ([f"piece:{branch}"] if branch else [])


def _kind(path: str) -> str:
    """A file's suffix, lower case ("" for none): what changed_scope compares an untracked root file by."""
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name.lstrip(".") else ""


def clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def clip_middle(s: str, n: int) -> str:
    """s within n characters with its end kept: `[verify] prepare (<command>) timed out` says the outcome last."""
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - n // 3 - 1] + "…" + s[-(n // 3):]


def _total(rows: list[dict[str, Any]]) -> int:
    return int(rows[0]["total"]) if rows else 0


def _recent(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """The rows since RECENT_DAYS ago, and how many older ones there are."""
    return [r for r in rows if r["recent"]], int(rows[0]["older"]) if rows else 0


def _git_ok(repo: Path, *args: str) -> int | None:
    """The exit code of a git command in repo, None when it did not finish within GIT_TIMEOUT."""
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=GIT_TIMEOUT,
                              stdin=subprocess.DEVNULL).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def merged_commits(repo: Path) -> list[str]:
    """The newest MERGED_DEPTH commits of HEAD's history (one git call, GIT_TIMEOUT); [] when git does not answer."""
    try:
        p = subprocess.run(["git", "-C", str(repo), "rev-list", f"--max-count={MERGED_DEPTH}", "HEAD"],
                           capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return p.stdout.split() if p.returncode == 0 else []


class Patches:
    """Whether HEAD has a commit's own patches under other commits (a cherry-pick): git's patch ids, as `git cherry
    HEAD <commit>` compares them, over merge-base..HEAD and merge-base..<commit> only, each match confirmed with the
    whitespace kept (`git patch-id --verbatim`). The comparisons of one brief
    share PATCH_TIMEOUT of their own git time (the brief's other git calls do not count: on a slow checkout they used
    it up first); once it has run out none is tried and the answer is unknown, so a long branch costs at most that."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.left = PATCH_TIMEOUT
        self.known: dict[str, str] = {}

    def _run(self, *args: str, stdin: str | None = None) -> str | None:
        if self.left <= 0:
            return None
        start = time.monotonic()
        try:
            p = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True,
                               timeout=self.left, input=stdin or "")  # no stdin: an empty one, never the hook's
        except (OSError, subprocess.TimeoutExpired):
            self.left = 0.0
            return None
        self.left -= time.monotonic() - start
        return p.stdout if p.returncode == 0 else None

    def copy(self, commit: str) -> str | None:
        """The newest commit of HEAD carrying one of commit's own (non-merge) patches when HEAD carries all of them,
        "" when it lacks one, None when git did not answer in time."""
        if commit in self.known:
            return self.known[commit]
        marks = self._run("rev-list", "--cherry-mark", "--left-right", "--no-merges", f"HEAD...{commit}")
        own = None if marks is None else self._run("rev-list", "--no-merges", commit, "--not", "HEAD")
        if marks is None or own is None:
            return None
        mine = own.split()
        if not mine or any(m.startswith(">") for m in marks.split()):
            self.known[commit] = ""
            return ""
        copies = [m[1:] for m in marks.split() if m.startswith("=") and m[1:] not in mine]  # newest first
        # git's patch ids leave whitespace out, so `value = "a b"` and `value = "ab"` pair up: each pair is
        # confirmed with the patch as it is (patch-id --verbatim), in the same time budget
        diffs = self._run("log", "--no-walk=unsorted", "--stdin", "-p", "--no-color", "--no-ext-diff",
                          "--format=commit %H", stdin="".join(f"{c}\n" for c in [*mine, *copies]))
        ids = None if diffs is None else self._run("patch-id", "--verbatim", stdin=diffs)
        if ids is None:
            return None
        verbatim = {c: p for p, c in (line.split() for line in ids.splitlines() if len(line.split()) == 2)}
        wanted = {verbatim[c] for c in mine if c in verbatim}  # an empty commit has no patch, as for git cherry
        held = {verbatim[c] for c in copies if c in verbatim}
        found = "" if not wanted <= held else next((c for c in copies if verbatim.get(c) in wanted), "")
        self.known[commit] = found
        return found


def _since(repo: Path, start: str, pathspecs: Sequence[str]) -> str:
    """The number of commits since start that changed pathspecs, "" when git did not answer in time."""
    try:
        n = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", f"{start}..HEAD", "--", *pathspecs],
                           capture_output=True, text=True, timeout=GIT_TIMEOUT).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        n = ""
    return n if n.isdigit() else ""


def _changed(n: str) -> str:
    return f"changed since ({n} commit{'' if n == '1' else 's'})" if n else "changed since"


def merge_mark(repo: Path, commit: str | None, patches: Patches) -> str | None:
    """An undecided completion's mark: MERGED when its commit is in HEAD's history, PICKED when HEAD has the commit's
    patches under other commits; None otherwise, or when git did not answer in time."""
    if not commit or _git_ok(repo, "cat-file", "-e", f"{commit}^{{commit}}") != 0:
        return None
    ancestor = _git_ok(repo, "merge-base", "--is-ancestor", commit, "HEAD")
    if ancestor == 0:
        return MERGED
    return PICKED if ancestor == 1 and patches.copy(commit) else None


def changed_after(repo: Path, since: datetime, paths: Sequence[str]) -> str:
    """The number of HEAD's commits after since (their committer date) that changed paths, "" when git did not
    answer in time. git walks back to DATE_SLACK before since and the dates are compared here: `--since` alone stops
    at the first older commit, so a commit dated before its parent (a clock step, a rebase) hid the changes behind it
    (review of PR #75); reading the whole history instead (or `--since-as-filter`, git 2.37) took a large repository
    past GIT_TIMEOUT for each finding."""
    try:
        p = subprocess.run(["git", "-C", str(repo), "log", "--format=%ct",
                            f"--since={(since - DATE_SLACK).isoformat()}", "HEAD", "--",
                            *[f":(literal){x}" for x in paths]], capture_output=True, text=True, timeout=GIT_TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if p.returncode != 0:
        return ""
    cutoff = since.timestamp()
    return str(sum(int(t) > cutoff for t in p.stdout.split() if t.isdigit()))


PASSED_UNDECIDED = "passed, not decided"  # rerun_reason of a pass that decided nothing


def first_parents(repo: Path) -> set[str] | None:
    """HEAD's first-parent line, as deep as merged_commits reads (one git call); None when git does not answer."""
    try:
        p = subprocess.run(["git", "-C", str(repo), "rev-list", "--first-parent", f"--max-count={MERGED_DEPTH}",
                            "HEAD"], capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return set(p.stdout.split()) if p.returncode == 0 and p.stdout.strip() else None


class MergedPasses:
    """The one rule for an undecided completion that is a merged pass nobody decides (usage check 2026-12-19 §1.1),
    shared by the code brief's fold and `benchbook status` so that the two cannot disagree: its re-run passed and
    decided nothing (rerun_reason; a failed or weakened commit still needs a person), and its commit reached HEAD by
    a merge (in HEAD's history, off HEAD's first-parent line) or by a cherry-pick (Patches). HEAD's own line is the
    branch's work, not a merge of it: workers committing on the lead's branch, the piece's worktree. A fast-forward
    merge puts a piece's commits on that line too, so they stay listed, with their mark.

    The pass is the completion's own evidence (row's n_support and n_refute, as v_claim_status counts the runs linked
    to it), not the newest run of its commit: a worker's later pass, linked to nothing, folded a completion whose
    re-run had refuted it (review of PR #75). When git gives HEAD's history but not its first-parent line, which
    commits are merges is unknown and nothing is folded."""

    def __init__(self, repo: Path, patches: Patches, history: Sequence[str] | None = None) -> None:
        heads = merged_commits(repo) if history is None else history
        line = first_parents(repo) if heads else None
        self.known = bool(heads) and line is not None  # a checkout whose history git gave
        self.merged = set(heads) - line if self.known and line is not None else set()
        self.patches = patches

    def __call__(self, row: dict[str, Any], attempts: list[dict[str, Any]], *, picks: bool = True) -> bool:
        """row: the completion (commit, status, n_support, n_refute); picks: whether a commit outside HEAD's history
        may be compared by patch (git calls, the brief's budget)."""
        commit = row.get("commit")
        if not self.known or not isinstance(commit, str) or not commit or row.get("status") != "proposed" \
                or not int(row.get("n_support") or 0) or int(row.get("n_refute") or 0) \
                or not rerun_reason(row["status"], attempts).startswith(PASSED_UNDECIDED):
            return False
        return commit in self.merged or (picks and bool(self.patches.copy(commit)))


def fold_merged(rows: list[dict[str, Any]], shown: int, rule: MergedPasses,
                attempts: dict[tuple[str, str], list[dict[str, Any]]]) -> tuple[list[dict[str, Any]], int]:
    """The rows without the merged passes (rule), and how many were left out. Patches are compared only until shown
    lines are kept, so past the lines the section shows a cherry-pick is not counted."""
    kept: list[dict[str, Any]] = []
    n = 0
    for r in rows:
        if rule(r, attempts.get((r["piece"], r["commit"]), []), picks=len(kept) < shown):
            n += 1
        else:
            kept.append(r)
    return kept, n

def validity(repo: Path, commit: str | None, paths: Sequence[str], *, literal: bool = True,
             patches: Patches | None = None) -> str | None:
    """T10: whether what was checked at commit still holds at HEAD for paths: the mark the brief line carries
    (UNCHANGED when the paths are the same at HEAD), or None when there is nothing to compare or git did not answer
    in time. With patches, a commit HEAD has only by cherry-pick is PICKED, changed since HEAD's copy of it; when
    their time has run out it is NOT_MERGED, as without them."""
    if not commit or not paths:
        return None
    if _git_ok(repo, "cat-file", "-e", f"{commit}^{{commit}}") != 0:
        return NOT_IN_CHECKOUT
    pathspecs = [f":(literal){path}" for path in paths] if literal else paths
    same = _git_ok(repo, "diff", "--quiet", commit, "HEAD", "--", *pathspecs)
    if same == 0:
        return UNCHANGED
    if same != 1:
        return None
    if _git_ok(repo, "merge-base", "--is-ancestor", commit, "HEAD") == 1:
        # The paths differ because HEAD never had this commit (a piece's branch read from the base or the lead's
        # branch before the merge), not because a later commit changed them: rev-list would count 0. Unless HEAD has
        # its patches under other commits: then the commits since that copy are the ones that changed the paths.
        if patches is None:
            return NOT_MERGED
        copy = patches.copy(commit)
        if not copy:  # HEAD lacks a patch, or there was no time left to compare: what HEAD's history says
            return NOT_MERGED
        n = _since(repo, copy, pathspecs)
        return f"{PICKED}, {_changed(n)}" if n != "0" and n else PICKED
    return _changed(_since(repo, commit, pathspecs))


def test_files(sig: str | None) -> list[str]:
    """The test files a signature names: the part before :: of its test ids (pytest's dotted class names become
    module paths)."""
    out: list[str] = []
    for m in _TEST_FILE.finditer(sig or ""):
        token = m.group(1).split(":")[-1]
        if "/" not in token and not token.endswith(".py") and "." in token:
            token = token.replace(".", "/") + ".py"
        if token and token not in out:
            out.append(token)
    return out


def group_key(sig: str) -> str:
    """What failures are grouped by: the signature, with each JUnit part that has GROUP_MIN_MORE or more other failing
    tests, all of one exception type (`, all <type>`), reduced to its check and that type (`unit:* OperationalError,
    many`), unless that type is an assertion's (_ASSERTION_TYPE)."""
    parts = []
    for part in sig.split("; "):
        m = _MANY.fullmatch(part)
        if m and m["all"] == m["type"] and int(m["more"]) >= GROUP_MIN_MORE and not _ASSERTION_TYPE.search(m["type"]):
            part = f"{m['check']}:* {m['type']}, many"
        parts.append(part)
    return "; ".join(parts)


def environment_suspected(key: str, shared_exact: bool = False) -> bool:
    """Whether a failure GROUP_PIECES pieces share (a group_key) reads as the environment's: every failing check of it
    timed out or failed JUnit tests with exception types that are known and not an assertion's. A part whose types are
    not all in the signature (an exit code and a hash of the last line, tsc errors, several JUnit tests of more than
    one type) is not evidence of the environment, and an assertion is the test's own verdict. The brief's grouped line
    says "environment suspected" and `benchbook status` counts `environment suspected` by this one
    rule (reviews of PR #75).

    SHARED_EXACT: the caller found the whole signature on GROUP_PIECES pieces or more (suspected_signatures), so a
    JUnit part without `, all <type>` counts by its first test's type."""
    for part in key.split("; "):
        if part.endswith((", many", ":timeout")):  # grouped by group_key: one type, not an assertion's
            continue
        if m := _MANY.fullmatch(part):
            known = m["all"] or (m["type"] if shared_exact else None)
        elif one := _ONE.fullmatch(part):
            known = one["type"]
        else:
            return False
        if not known or _ASSERTION_TYPE.search(known):
            return False
    return True


def suspected_signatures(rows: Iterable[tuple[str, str]]) -> set[str]:
    """The failure signatures that read as the environment's, from (piece, signature) pairs of failed re-runs: one
    rule for the brief's grouped line, `benchbook status`, `check reverify` and `doctor`.

    A group_key GROUP_PIECES pieces or more share is suspected as a whole when environment_suspected(key) holds. When
    it holds only by a part's first type (a JUnit part without `, all <type>`: recorded before 0.4.0, or of several
    types), only a signature that GROUP_PIECES pieces share whole, every part's hash included, is: the same set of
    tests failing the same way on pieces that changed different things (work order 6, W1). Signatures that differ in
    any part are not, though their unreduced parts match (external review of PR #78). The signature carries no mark of
    the version that wrote it, so a current several-type part shared whole counts the same way as a 0.3.0 one."""
    by_key: dict[str, set[str]] = {}
    by_sig: dict[str, set[str]] = {}
    sigs: dict[str, set[str]] = {}
    for piece, sig in rows:
        key = group_key(sig)
        by_key.setdefault(key, set()).add(str(piece))
        by_sig.setdefault(sig, set()).add(str(piece))
        sigs.setdefault(key, set()).add(sig)
    out: set[str] = set()
    for key, names in by_key.items():
        if len(names) < GROUP_PIECES:
            continue
        if environment_suspected(key):
            out |= sigs[key]
        elif environment_suspected(key, shared_exact=True):
            out |= {s for s in sigs[key] if len(by_sig[s]) >= GROUP_PIECES}
    return out


def failing_base(metrics: Any) -> str | None:
    """The base a failed run's every failing check also fails at, the same way (metrics.base_attribution, W2), when a
    lead recorded that base for the piece (source piece), else None: the rule status's rerun_base counts by
    (code/status.py PIECE_STATES), so the brief, status and reverify say the same of one run. A default or --base
    merge-base is where a piece's own goal tests fail too. Shown so a lead fixes the piece below first; decides
    nothing."""
    m = metrics if isinstance(metrics, dict) else {}
    a, ran = m.get("base_attribution"), m.get("checks")
    if not isinstance(a, dict) or not isinstance(ran, dict) or not isinstance(a.get("merge_base"), str):
        return None
    if a.get("source") != "piece":
        return None
    at = a.get("checks")
    at = at if isinstance(at, dict) else {}
    failing = [k for k, v in ran.items() if v in ("fail", "timeout")]
    return a["merge_base"] if failing and all(at.get(k) == "fails_at_base" for k in failing) else None


def _at_base(metrics: Any) -> str:
    return f" · fails at its base {sha[:12]} too" if (sha := failing_base(metrics)) else ""


def group_discarded(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Discarded approaches as the brief lists them, in the order given: the claims whose failures share a group_key
    on GROUP_PIECES pieces or more become one item at the place of the first (its id, payload and last_at), with all
    of them under "rows"; the others stay one item each. A noted dead end (payload.noted_by) is never grouped: its
    signature is a person's reason, not a failure."""
    pieces: dict[str, set[str]] = {}
    keys: dict[int, str] = {}
    for i, r in enumerate(rows):
        pl = r["payload"] or {}
        if isinstance(sig := pl.get("signature"), str) and sig and not pl.get("noted_by"):
            keys[i] = group_key(sig)
            pieces.setdefault(keys[i], set()).add(str(pl.get("piece")))
    common = {k for k, names in pieces.items() if len(names) >= GROUP_PIECES}
    out: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    for i, r in enumerate(rows):
        key = keys.get(i)
        if key not in common:
            out.append(r)
        elif key in groups:
            groups[key]["rows"].append(r)
        else:
            groups[key] = {**r, "rows": [r]}
            out.append(groups[key])
    return out


def _names(xs: Any, n: int = 3) -> str:
    names = [clip(x, 80) for x in xs if isinstance(x, str)] if isinstance(xs, list) else []
    return ", ".join(names[:n]) + (f" (+{len(names) - n})" if len(names) > n else "")


def rerun_reason(status: str, attempts: list[dict[str, Any]]) -> str:
    """Why a completion a re-run looked at is not decided, from its attempts' metrics (oldest first), as check verify's
    decision reads them (checks._decide): a guarded test weakened, fewer tests, [checks] changed, runs that disagree,
    a failed check, or a pass that decided nothing (a worker's run, not every declared check)."""
    from ...core.ledger import attempt_summary

    summaries = [attempt_summary(UUID(int=0), "", m) for m in attempts]
    passed = bool(summaries) and summaries[-1]["passed"]
    guarded = [a for a in summaries if a["guard_weakened"] is True]
    weakened = sorted({f for a in guarded for f in a["weakened_files"]})
    reasons = {str(f): str(r) for m in attempts if isinstance(m.get("guard_weakened_reasons"), dict)
               for f, r in m["guard_weakened_reasons"].items()}  # the newest attempt's reason last, so it is kept
    weakened = [f"{f} ({reasons[f]})" if f in reasons else f for f in weakened]
    fewer = sorted({c for m in attempts for c in m.get("fewer_tests_checks") or [] if isinstance(c, str)})
    why = ([f"tests weakened: {_names(weakened)}"] if weakened else []) + (
        [f"fewer tests in {_names(fewer)}"] if fewer else [])
    if not why and guarded:
        why.append("tests weakened")
    if any(a["checks_changed"] is True for a in summaries):
        why.append("[checks] changed")
    if why:
        return f"{'passed, ' if passed else ''}needs review ({'; '.join(why)})"
    if not summaries:
        return "no matching check attempt"
    if status == "inconclusive":
        return "runs disagree (inconclusive)"
    if not passed:
        ran = attempts[-1].get("checks")
        failed = [k for k, v in ran.items() if v != "ok"] if isinstance(ran, dict) else []
        return f"failed ({_names(failed)})" if failed else "failed"
    return "passed, not decided (a lead's re-run of every declared check decides)"


def plan_section(lg: Ledger, conn: Any, repo: Path | None, patches: Patches | None, history: Sequence[str],
                 now: datetime, limit: int) -> Section | None:
    """The plan's open pieces, what needs the lead first; None without a plan. A started piece without a record for
    RECENT_DAYS is only counted. One nobody started is counted only when the whole plan has been quiet that long: in a
    plan of several days it is the work that is left, and a new session's lead has no other record of it."""
    from ...code.plan import BLOCKED, IN_FULL, MERGED, READY, board

    b = board(lg, repo, conn=conn, patches=patches, history=history)
    active = [i.active_at for i in b.items if i.active_at is not None]
    since = now - timedelta(days=RECENT_DAYS)
    quiet = not active or max(active) < since
    fresh = [i for i in b.open if (not quiet if i.state in (READY, BLOCKED)
                                   else i.active_at is not None and i.active_at >= since)]
    older, merged = len(b.open) - len(fresh), b.count(MERGED)
    if not b.open and (quiet or not merged):
        return None
    s = Section(f"Plan ({{shown}} of {len(b.open)} open" + (f", {merged} merged" if merged else "") + ")",
                [f"- {i.state}: {clip(i.piece, 60)} ({i.task}) {clip(i.note or i.goal, 160)}" for i in fresh[:limit]],
                total=len(fresh), hint="benchbook plan")
    if any(i.state in (READY, BLOCKED) for i in fresh[:limit]):
        s.foot = [IN_FULL]
    if older:
        s.foot = [*s.foot, f"({older} older than {RECENT_DAYS} days: benchbook plan)"]
    if not b.open:
        s.tail = [f"- every piece is merged ({merged})"]
    return s


def compile_brief(lg: Ledger, task_id: UUID | None, budget_tokens: int = 2000, *, now: datetime | None = None,
                  log: bool = True, partition: str | None = None, tags: Sequence[str] | None = None,
                  repo: Path | None = None, max_chars: int | None = None) -> str:
    """partition is accepted for the compiler interface and not read: a code project's partition is the piece, and
    the brief is scoped by tags. repo: the checkout whose HEAD the validity marks compare with (T10); max_chars: a
    character limit applied with the token budget (the boundary hooks pass 6,000)."""
    from ...core.lookup import checked

    limit = int(budget_tokens) * 105 // 100
    if limit < 1:
        raise ValidationFailed(["budget_tokens: must be positive"])
    p = lg.project
    scope = Scope.of(tags)
    limits = {**LIMITS, **{k: int(v) for k, v in lg.pack.brief_limits.items() if k in LIMITS}}
    labels = lg.pack.brief_labels
    merged: list[str] = []
    label = scope.label()
    heads = merged_commits(repo) if repo is not None else []
    patches = Patches(repo) if repo is not None else None
    folded = {"rerun": 0, "reported": 0}  # undecided completions whose commit HEAD has (fold_merged)
    with lg._conn() as conn:
        if repo is not None and not scope.everything and heads:
            # The pieces whose reported commit HEAD contains: on an integration branch their records (a worker's
            # findings, a lead's noted dead end, tagged piece:<piece>) belong to this checkout as much as its own
            # piece's do, and the second boundary pilot's brief left them out.
            merged = [r["piece"] for r in conn.execute(MERGED_PIECES, (p.id, heads))
                      if f"piece:{r['piece']}" not in scope.exact]
            scope = Scope(scope.exact + tuple(f"piece:{m}" for m in merged), scope.prefixes)
        if now is None:
            now = conn.execute("SELECT now() AS t").fetchone()["t"]
        assert now is not None
        params = {**scope.params(p.id, FETCH), "since": now - timedelta(days=RECENT_DAYS)}
        task = None
        if task_id is not None:
            task = conn.execute("SELECT id, title, tags FROM benchbook.tasks WHERE id=%s", (task_id,)).fetchone()
        discarded = conn.execute(DISCARDED, params).fetchall()
        findings = conn.execute(FINDINGS, params).fetchall()
        in_project = None if scope.everything else int(conn.execute(FINDINGS_IN_PROJECT, params).fetchone()["n"])
        occupied = conn.execute(OCCUPIED, params).fetchall()
        verified = conn.execute(VERIFIED, params).fetchall()
        plan = plan_section(lg, conn, repo, patches, heads, now, limits["plan"]) if lg.role != "worker" else None
        reported, reported_older = _recent(conn.execute(REPORTED, params).fetchall())
        rerun, rerun_older = _recent(conn.execute(RERUN, params).fetchall())
        totals = {"rerun": _total(rerun), "reported": _total(reported)}
        attempts: dict[tuple[str, str], list[dict[str, Any]]] = {}
        if rerun:  # every row read, not only the shown ones: which may be folded depends on them
            for r in conn.execute(RERUN_ATTEMPTS, (p.id, [x["piece"] for x in rerun], [x["commit"] for x in rerun])):
                attempts.setdefault((r["piece"], r["commit"]), []).append(r["metrics"] or {})
        if repo is not None and patches is not None and heads:
            rerun, folded["rerun"] = fold_merged(rerun, limits["rerun"], MergedPasses(repo, patches, heads), attempts)
        piece_paths: dict[str, list[str]] = {}
        if repo is not None and verified:
            for r in conn.execute(PIECE_PATHS, (p.id, [v["piece"] for v in verified[: limits["verified"]]])):
                piece_paths[r["piece"]] = [str(x) for x in r["paths"] or [] if isinstance(x, str)]

    # the lines of the section: one per signature that failed on GROUP_PIECES pieces or more, else one per claim; the
    # claims past FETCH count one line each
    discarded_total = max(0, _total(discarded) - len(discarded))
    env_sigs = suspected_signatures((str(pl.get("piece")), pl["signature"]) for r in discarded
                                    if isinstance(sig := (pl := r["payload"] or {}).get("signature"), str) and sig
                                    and not pl.get("noted_by"))
    discarded = group_discarded(discarded)
    discarded_total += len(discarded)
    # a failure on many pieces first, whatever its age: it asks to fix the environment before any one piece's approach
    # is read, and a field group of 15 pieces whose last failure was older sat in the "+4 more" (usage check §1.4)
    discarded = [r for r in discarded if "rows" in r] + [r for r in discarded if "rows" not in r]

    marks: dict[Any, str] = {}
    if repo is not None and patches is not None:  # T10: computed when read, never stored; only the lines shown
        for r in verified[: limits["verified"]]:
            # the files the commit changed (recorded since the second boundary pilot), else the piece's declared
            # paths, else the directories: a directory also holds the other pieces' files, whose merges marked every
            # piece "changed since" in that pilot
            files = [str(x) for x in r["files"] or [] if isinstance(x, str)] if isinstance(r["files"], list) else []
            declared = piece_paths.get(r["piece"])
            paths = files or declared or [str(x) for x in r["paths"] or [] if isinstance(x, str)]
            # Task declarations may contain glob patterns; the recorded Git paths and directory prefixes are literal.
            if (m := validity(repo, r["commit"], paths, literal=bool(files) or not declared,
                              patches=patches)) is not None:
                marks[r["id"]] = m
        seen: dict[tuple[str, tuple[str, ...]], bool] = {}

        def test_changed(r: dict[str, Any]) -> bool:
            pl = r["payload"] or {}
            key = (str(pl.get("commit")), tuple(test_files(pl.get("signature"))))
            if key not in seen:
                seen[key] = bool(key[1]) and validity(repo, pl.get("commit"), key[1]) not in (
                    None, UNCHANGED, *NOT_IN_HEAD)
            return seen[key]

        stale = []
        for r in discarded[: limits["discarded"]]:
            # each claim of a grouped failure by its own commit: the newest one alone marked the whole group
            changed = sum(map(test_changed, r.get("rows") or [r]))
            if changed == len(r.get("rows") or [r]):
                marks[r["id"]] = "test changed since"
                stale.append(r)
            elif changed:  # current for the others, so it keeps its place
                marks[r["id"]] = f"test changed since for {changed} of {len(r['rows'])} claims"
        for r in [*rerun[: limits["rerun"]], *reported[: limits["reported"]]]:
            if (m := merge_mark(repo, r["commit"], patches)) is not None:
                marks[r["id"]] = m
        for r in findings[: limits["findings"]]:
            # usage check §1.6: 79 open findings, fixed and stale ones alike; a file changed since says to look again
            files = [t[len(FILE_TAG):] for t in r["tags"] if t.startswith(FILE_TAG)][:3]
            if files and (n := changed_after(repo, r["created_at"] + FINDING_MARGIN, files)) not in ("", "0"):
                marks[r["id"]] = _changed(n).replace("changed since", "file changed since", 1)
        if stale:  # an approach whose failing test changed since goes to the end of its section, a group too
            discarded = [r for r in discarded if r not in stale] + stale

    head = [f"# benchbook brief · {p.id} · {now.astimezone(UTC):%Y-%m-%d %H:%MZ}", f"Goal: {clip(p.goal, 300)}",
            f"Scope: {clip(label, 300)}" + (f" + {len(merged)} piece{'' if len(merged) == 1 else 's'} merged into "
                                             "HEAD" if merged else "")]
    if task is not None:
        t_tags = f" · tags: {clip(', '.join(task['tags']), 200)}" if task["tags"] else ""
        head.append(f'Your task {short("task", task["id"])}: "{clip(task["title"], 200)}"{t_tags}')

    def mark(r: dict[str, Any]) -> str:
        return f" · {marks[r['id']]}" if r["id"] in marks else ""

    def discarded_line(r: dict[str, Any]) -> str:
        pl = r["payload"] or {}
        approach = pl.get("approach") or "(no approach named)"
        first = f" · first {short('experiment', pl['first_attempt'])}" if pl.get("first_attempt") else ""
        when = f", last {age(now, r['last_at'])}" if r["last_at"] else ""
        return (f"- {short('claim', r['id'])} {clip(approach, 60)} on {clip(pl.get('piece', '?'), 60)}: "
                f"{clip(pl.get('signature', ''), 160)}{first} · ×{r['n_support']}{when}{_at_base(r.get('last_run'))}"
                f"{mark(r)}")

    def common_line(r: dict[str, Any]) -> str:
        rows = r["rows"]
        named = list(dict.fromkeys(str((x["payload"] or {}).get("piece") or "?") for x in rows))
        when = f", last {age(now, r['last_at'])}" if r["last_at"] else ""
        sigs = len({(x["payload"] or {}).get("signature") for x in rows})
        other = f" (+{sigs - 1} signature{'s' if sigs > 2 else ''} of the same error)" if sigs > 1 else ""
        # pieces stacked on one broken base share its failure exactly: that is the base's, not the environment's (W2)
        bases = [b for x in rows if (b := failing_base(x.get("last_run")))]
        at_base = (f" · fails at its base {bases[0][:12]} too" if len(bases) == len(rows) and len(set(bases)) == 1
                   else f" · {len(bases)} of {len(rows)} claims fail at their base too" if bases else "")
        suspected = ", environment suspected" if len(bases) < len(rows) and all(
            (x["payload"] or {}).get("signature") in env_sigs for x in rows) else ""
        return (f"- {short('claim', r['id'])} same failure on {len(named)} pieces{suspected}: "
                f"{clip((r['payload'] or {}).get('signature', ''), 160)}{other} · {_names(named)} · "
                f"{len(rows)} claims, ×{sum(int(x['n_support']) for x in rows)}{when}{at_base}{mark(r)}"
                + (" → benchbook check reverify" if suspected else ""))

    def finding_line(r: dict[str, Any]) -> str:
        files = [t[len(FILE_TAG):] for t in r["tags"] if t.startswith(FILE_TAG)]
        where = f" ({clip(', '.join(files[:3]), 120)}{' …' if len(files) > 3 else ''})" if files else ""
        reports = f" · {r['n_support']} reports" if r["n_support"] > 1 else ""
        # who it came from, as first recorded: the piece that reported it, the lead's finding add, or neither
        piece = next((t[len(PIECE_TAG):] for t in r["tags"] if t.startswith(PIECE_TAG)), None)
        origin = clip(piece, 60) if piece else "lead" if r["noted"] else "no piece"
        return (f'- {short("claim", r["id"])} [{origin}] "{clip(r["statement"], 160)}"{where}{reports}'
                f" · {age(now, r['created_at'])}{mark(r)}")

    def occupied_line(r: dict[str, Any]) -> str:
        spec = r["spec"] or {}
        paths = [str(x) for x in spec.get("paths") or []]
        extra = [t for t in r["tags"] if t not in ("intent", "piece") and not t.startswith("piece:")]
        shown = ", ".join(clip(x, 80) for x in paths[:4]) + (f" (+{len(paths) - 4})" if len(paths) > 4 else "")
        tags_s = f" [{clip(', '.join(extra), 80)}]" if extra else ""
        return (f"- {short('task', r['id'])} {clip(spec.get('piece', '?'), 60)} by {r['agent']}, "
                f"{max(0, r['lease_left_s']) // 60}m left{tags_s}: {shown or '(no paths)'}")

    def verified_line(r: dict[str, Any]) -> str:
        return (f"- {clip(r['piece'] or '?', 60)} at {str(r['commit'] or '?')[:12]} ({short('claim', r['id'])}, "
                f"verified {age(now, r['decided_at'])}, checked: {checked(r['last_oracle'], labels)}){mark(r)}")

    def rerun_line(r: dict[str, Any]) -> str:
        when = f"re-run {age(now, r['last_at'])}" if r["last_at"] else "re-run"
        return (f"- {clip(r['piece'] or '?', 60)} at {str(r['commit'] or '?')[:12]} ({short('claim', r['id'])}, "
                f"{when}: {rerun_reason(r['status'], attempts.get((r['piece'], r['commit']), []))})"
                f"{_at_base(r.get('refuted_by'))}{mark(r)}")

    def reported_line(r: dict[str, Any]) -> str:
        state = f"checked: {checked(None, labels)}"
        if r["error_at"] is not None:
            why = _ENVIRONMENT_NOTE.search(r["error_notes"] or "")
            state = f"re-run error {age(now, r['error_at'])}" + (f": {clip_middle(why[1], 120)}" if why else "")
        return (f"- {clip(r['piece'] or '?', 60)} at {str(r['commit'] or '?')[:12]} ({short('claim', r['id'])}, "
                f"reported {age(now, r['created_at'])}, {state}){mark(r)}")

    def section(title: str, rows: list[dict[str, Any]], line: Any, key: str, hint: str, older: int = 0,
                total: int | None = None) -> Section:
        merged = folded.get(key, 0)
        if key in folded:
            total = totals[key] - merged
        s = Section(title, [line(r) for r in rows[: limits[key]]], total=_total(rows) if total is None else total,
                    hint=hint)
        s.foot = [f"({merged} merged without a decision)"] * bool(merged) + [
            f"({older} older than {RECENT_DAYS} days: {hint})"] * bool(older)
        if not rows and not s.foot:
            s.tail = ["- none recorded"]
        return s

    def discarded_title(shown: int) -> str:
        """With no line it shows naming an approach the section lists failures, not approaches (usage check §1.7: all
        26). A grouped line names none, and the lines the budget leaves out do not count (review of PR #75)."""
        named = not discarded or any((r["payload"] or {}).get("approach") for r in discarded[:shown] if "rows" not in r)
        title = "Discarded approaches, do not repeat" if named else "Failed re-runs by signature"
        return title + " ({shown} of {total})"

    failed_runs = section(discarded_title(limits["discarded"]), discarded,
                          lambda r: common_line(r) if "rows" in r else discarded_line(r), "discarded",
                          "benchbook search --tags discarded", total=discarded_total)
    sections = [
        *([plan] if plan is not None else []),
        section("Last verified commit per piece ({shown} of {total})", verified, verified_line, "verified",
                "benchbook search --kind claim --status verified"),
        *([section("Re-run, not decided ({shown} of {total})", rerun, rerun_line, "rerun",
                   "benchbook search --kind completion --status proposed,inconclusive --limit 200", rerun_older)]
          if rerun or rerun_older or folded["rerun"] else []),
        section("Reported done, not re-run ({shown} of {total})", reported, reported_line, "reported",
                "benchbook search --kind completion --status proposed --limit 200", reported_older),
        failed_runs,
        section("Open out-of-scope findings ({shown} of {total}"
                + (f" in scope, {in_project} in project)" if in_project not in (None, _total(findings)) else ")"),
                findings, finding_line, "findings",
                "benchbook search --tags out-of-scope"),
        section("Occupied paths ({shown} of {total} live pieces)", occupied, occupied_line, "occupied",
                "benchbook piece list"),
    ]

    def render() -> str:
        failed_runs.title = discarded_title(failed_runs.shown)
        lines = list(head)
        for s in sections:
            lines += s.render()
        return "\n".join(lines) + "\n" + FOOTER

    def over(text: str) -> bool:
        return estimate_tokens(text) > limit or (max_chars is not None and len(text) > max_chars)

    out = render()
    while over(out) and sections:
        if sections[-1].shown:
            sections[-1].shown -= 1
        else:
            sections.pop()
        out = render()
    if over(out):
        raise ValidationFailed(["budget_tokens: too small for the brief header and footer; request a larger budget"])
    if log:
        with lg._conn() as conn:
            conn.execute("INSERT INTO benchbook.brief_log(project_id, agent_id, task_id, tokens_est)"
                         " VALUES (%s,%s,%s,%s)", (p.id, lg.agent, task_id, estimate_tokens(out)))
    return out
