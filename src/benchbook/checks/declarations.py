"""Which checks a verification runs: the declarations of the merge-base, or the ones a lead pinned in the ledger before
the work started (T01), and whether a pin moved since the first attempt."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from .. import config as localcfg
from ..config import CheckSpec, VerifyPrep, parse_checks, parse_guard, parse_verify
from ..errors import BenchbookError
from .gitrepo import _git, _Unreadable, config_at, resolve_commit

if TYPE_CHECKING:
    from ..core.ledger import Ledger

# Used when the merge-base declares no [guard] paths: a guard that is silently empty would report "untouched".
DEFAULT_GUARD_PATHS = ("tests/**", "**/conftest.py", ".benchbook/config.toml")
PIECE = re.compile(r"\S{1,100}")
# The ledger credentials a verifier may hold (integrations/github-action exports the first two), under both prefixes,
# and libpq's own password sources. check verify runs the commit's code without them: the code under test is the
# implementer's, and must not write to the ledger as the verifier.
# Checks pinned in the ledger (T01): a note claim tagged PIN_TAG and piece:<piece>, or piece:* for the project. The
# declarations a lead pins before the work starts stand in for committed ones when the merge-base has no config.
PIN_TAG = "checks-pin"
PROJECT_PIN = "*"
# The guard base a lead recorded for a piece (benchbook piece base): a note claim tagged GUARD_BASE_TAG and
# piece:<piece>, payload {"ref", "sha"}. Stacked pieces each branch from another piece, not from the project's base.
GUARD_BASE_TAG = "guard-base"
DEFAULT_BASE = "origin/main"
# Where the guard base of a run came from (metrics.guard_base_source), in the order guard_base_ref tries them.
BASE_SOURCES = ("cli", "piece", "config", "default")
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")  # sha-1, or sha-256 in a repository made with it


@dataclass
class Base:
    ref: str
    sha: str
    merge_base: str
    config_path: str
    checks: dict[str, CheckSpec]
    guard_paths: list[str]
    guard_declared: bool
    source: str = "merge-base"  # merge-base: committed config.toml; pin: checks pinned in the ledger (T01)
    pin_id: UUID | None = None
    checks_sha256: str | None = None  # the pin's hash of its checks, guard paths and verify table
    prep: VerifyPrep = field(default_factory=VerifyPrep)  # [verify]: what the worktree needs first (T02)
    pin_piece: str | None = None  # the scope of the pin that ran: a piece, or PROJECT_PIN
    base_source: str = "default"  # which of BASE_SOURCES gave ref (guard_base_ref)


@dataclass
class Pin:
    """Checks pinned in the ledger: a note claim (PIN_TAG) with the declarations in its payload."""
    id: UUID
    author: str
    piece: str  # PROJECT_PIN for the project's pin
    checks: dict[str, CheckSpec]
    guard_paths: list[str]
    verify: dict[str, Any]
    sha256: str
    source: str  # config: pinned from the working tree's config.toml; cli: from --check
    created_at: Any = None


def pin_hash(checks: dict[str, CheckSpec], guard_paths: Sequence[str], verify: dict[str, Any] | None) -> str:
    """The hash a pin keeps: its checks, guard paths and verify table serialised with sorted keys."""
    body = {"checks": {n: {"cmd": s.cmd, "junit": s.junit, "timeout": s.timeout} for n, s in checks.items()},
            "guard_paths": list(guard_paths), "verify": verify or {}}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def parse_check_options(items: Sequence[str]) -> dict[str, CheckSpec]:
    """--check NAME=CMD (repeatable) as CheckSpecs. A command with {junit} reads its JUnit report."""
    table: dict[str, Any] = {}
    for item in items:
        name, sep, cmd = item.partition("=")
        if not sep or not name.strip() or not cmd.strip():
            raise BenchbookError(f"--check {item!r}: expected NAME=CMD")
        if name.strip() in table:
            raise BenchbookError(f"--check: {name.strip()} given twice")
        table[name.strip()] = {"cmd": cmd.strip(), "junit": "{junit}" in cmd}
    return parse_checks(table, "--check")


def pin_checks(lg: Ledger, piece: str | None, specs: dict[str, CheckSpec], guard_paths: Sequence[str],
               verify: dict[str, Any] | None = None, *, source: str = "cli") -> tuple[Pin, bool]:
    """Pin the checks of PIECE (None: the project's) in lg's name. Returns the pin in effect and whether it is new:
    pinning what the latest pin of that scope already holds records nothing."""
    from ..core.dedup import statement_hash

    if not specs:
        raise BenchbookError("nothing to pin: no [checks.<name>] in config.toml and no --check NAME=CMD")
    scope = PROJECT_PIN if piece is None else piece
    if scope != PROJECT_PIN and not PIECE.fullmatch(scope):
        raise BenchbookError("piece: 1-100 characters without spaces")
    sha = pin_hash(specs, guard_paths, verify)
    latest = _pins(lg, scope)
    if latest and latest[0].sha256 == sha and latest[0].author == lg.agent:
        return latest[0], False
    payload = {"piece": scope, "sha256": sha, "pin_source": source, "guard_paths": list(guard_paths),
               "verify": verify or {},
               "checks": {n: {"cmd": s.cmd, "junit": s.junit, "timeout": s.timeout} for n, s in specs.items()}}
    what = "the project" if scope == PROJECT_PIN else f"piece {scope}"
    statement = f"checks pinned for {what}: {', '.join(specs)} ({sha[:12]})"
    # Every pin is its own claim: a later pin of the same text must still be the latest one.
    c = lg._propose_claim("note", statement, payload, [PIN_TAG, f"piece:{scope}"],
                          _dedup_hash=statement_hash(f"{statement}\0{uuid4().hex}"))
    return _pins(lg, scope, only=c.id)[0], True


_PINS = ("SELECT id, author, payload, created_at FROM benchbook.claims WHERE project_id = %s AND kind = 'note'"
         " AND tags @> %s AND payload ->> 'piece' = %s ORDER BY created_at DESC, id DESC")


def pin_query(project_id: str, scope: str = PROJECT_PIN) -> tuple[str, tuple[Any, ...]]:
    """The SQL and parameters that read the pins of a scope, newest first (rows for pin_from_row)."""
    return _PINS, (project_id, [PIN_TAG, f"piece:{scope}"], scope)


def pin_from_row(r: dict[str, Any], scope: str) -> Pin | None:
    """The Pin a row of pin_query holds, None when its payload is unreadable."""
    p = r["payload"] if isinstance(r["payload"], dict) else {}
    try:
        specs = parse_checks(p.get("checks"), f"pin {r['id']}")
        guard, _ = parse_guard({"paths": p.get("guard_paths") or []}, f"pin {r['id']}")
        raw = p.get("verify")
        verify: dict[str, Any] = raw if isinstance(raw, dict) else {}
        parse_verify(verify, f"pin {r['id']}")
    except BenchbookError:
        return None
    return Pin(r["id"], str(r["author"]), scope, specs, guard, verify, str(p.get("sha256") or ""),
               str(p.get("pin_source") or "cli"), r["created_at"])


def _pins(lg: Ledger, scope: str, *, only: UUID | None = None) -> list[Pin]:
    """The pins of a scope, newest first (unreadable ones skipped)."""
    sql, params = pin_query(lg.project_id, scope)
    return [p for r in lg.sql_internal(sql, params)
            if (only is None or r["id"] == only) and (p := pin_from_row(r, scope)) is not None]


def pinned(lg: Ledger, piece: str, exclude: set[str] | frozenset[str] = frozenset()) -> Pin | None:
    """The pin check verify uses for PIECE when the merge-base has no config: the newest pin of the piece, else the
    newest pin of the project, leaving out pins written by any agent in exclude (the implementers)."""
    for scope in (piece, PROJECT_PIN):
        for p in _pins(lg, scope):
            if p.author not in exclude:
                return p
    return None


_FIRST_ATTEMPT = ("SELECT min(created_at) AS t FROM benchbook.experiments_valid"
                  " WHERE project_id = %s AND config ->> 'piece' = %s")


def pin_command(scope: str | None) -> str:
    """The command that pins a scope again from config.toml: a piece's pin is renewed only by pinning that piece, since
    check verify reads the piece's own pin before the project's. The piece is one shell word, after -- when it starts
    with a dash (a valid piece name that the CLI would read as an option)."""
    import shlex

    cmd = "benchbook --agent lead check pin"
    if scope is None or scope == PROJECT_PIN:
        return cmd
    return f"{cmd} {'-- ' if scope.startswith('-') else ''}{shlex.quote(scope)}"


def pin_stale(pin: Pin, repo: Path) -> bool:
    """A pin taken from config.toml that the working tree's config.toml no longer hashes to: what runs is the pin,
    not the edited file, until someone pins again (`benchbook --agent lead check pin`)."""
    if pin.source != "config":
        return False
    cfg = localcfg.load(repo)
    return pin_hash(cfg.checks, cfg.guard_paths, cfg.verify.table()) != pin.sha256


def pin_changed(lg: Ledger, pin: Pin, piece: str, repo: Path, exclude: set[str] | frozenset[str]) -> bool:
    """Whether the pinned checks changed under the work (T01): the working tree's config.toml no longer matches a pin
    taken from it (pin_stale), or the piece's first attempt ran under another pin (or none) than the one in effect
    now."""
    if pin_stale(pin, repo):
        return True
    first = lg.sql_internal(_FIRST_ATTEMPT, (lg.project_id, piece))[0]["t"]
    if first is None or pin.created_at is None or pin.created_at <= first:
        return False
    before = [p for scope in (piece, PROJECT_PIN) for p in _pins(lg, scope)
              if p.author not in exclude and p.created_at is not None and p.created_at <= first]
    return not before or max(before, key=lambda p: p.created_at).sha256 != pin.sha256


@dataclass
class PieceBase:
    """A guard base recorded for a piece: a note claim (GUARD_BASE_TAG) naming the ref and the commit it resolved to."""
    id: UUID
    author: str
    piece: str
    ref: str
    sha: str
    role: str | None = None  # the author's role in the project: only a lead's record counts (piece_base)


@dataclass
class GuardBase:
    """What guard_base_ref picked: the commit-ish to resolve, where it came from (BASE_SOURCES), and the name shown
    for it (the ref a lead recorded, rather than its sha)."""
    ref: str
    source: str
    label: str


_PIECE_BASES = ("SELECT c.id, c.author, c.payload, a.role FROM benchbook.claims c"
                " LEFT JOIN benchbook.agents a ON a.project_id = c.project_id AND a.id = c.author"
                " WHERE c.project_id = %s AND c.kind = 'note' AND c.tags @> %s ORDER BY c.created_at DESC, c.id DESC")


def _piece_bases(lg: Ledger, piece: str, *, only: UUID | None = None) -> list[PieceBase]:
    """The guard bases recorded for PIECE, newest first (records without a full sha skipped)."""
    out = []
    for r in lg.sql_internal(_PIECE_BASES, (lg.project_id, [GUARD_BASE_TAG, f"piece:{piece}"])):
        p = r["payload"] if isinstance(r["payload"], dict) else {}
        sha = p.get("sha")
        if (only is None or r["id"] == only) and isinstance(sha, str) and _SHA.fullmatch(sha):
            out.append(PieceBase(r["id"], str(r["author"]), piece, str(p.get("ref") or sha), sha,
                                 str(r["role"]) if r["role"] else None))
    return out


def can_record_base(lg: Ledger, piece: str) -> None:
    """Raise unless lg may record PIECE's guard base: checked before `piece start --base` takes any paths."""
    from ..core.ledger import DECIDERS

    if not PIECE.fullmatch(piece):
        raise BenchbookError("piece: 1-100 characters without spaces")
    if lg.role not in DECIDERS:
        raise BenchbookError(f"a piece's guard base is the lead's: {lg.agent} has role {lg.role}, and only a record by "
                             "an orchestrator or human counts (benchbook --agent lead piece base PIECE REF)")


def stored_guard_base(metrics: Any) -> GuardBase | None:
    """The base an attempt in the ledger ran against (guard_base_sha and guard_base_source), None when it does not
    say (recorded before they were). A request resumed from its stored attempt finishes against that base, not one
    recorded since: the stored guard columns were computed there, and its retry runs the checks declared there."""
    m = metrics if isinstance(metrics, dict) else {}
    sha, source = m.get("guard_base_sha"), m.get("guard_base_source")
    if isinstance(sha, str) and _SHA.fullmatch(sha) and source in BASE_SOURCES:
        return GuardBase(sha, str(source), sha)
    return None


def record_piece_base(lg: Ledger, piece: str, ref: str, sha: str) -> tuple[PieceBase, bool]:
    """Record SHA (what REF resolved to) as the guard base of PIECE in lg's name. Returns the record in effect and
    whether it is new: recording the sha the newest record by the same agent holds records nothing, as for a pin."""
    from ..core.dedup import statement_hash

    can_record_base(lg, piece)
    if not _SHA.fullmatch(sha):
        raise BenchbookError(f"not a full commit sha: {sha!r}")
    latest = _piece_bases(lg, piece)
    if latest and latest[0].sha == sha and latest[0].author == lg.agent:
        return latest[0], False
    statement = f"guard base of piece {piece}: {ref} ({sha[:12]})"
    # Every record is its own claim: a later record of the same base must still be the newest one.
    c = lg._propose_claim("note", statement, {"ref": ref, "sha": sha}, [GUARD_BASE_TAG, f"piece:{piece}"],
                          _dedup_hash=statement_hash(f"{statement}\0{uuid4().hex}"))
    return _piece_bases(lg, piece, only=c.id)[0], True


def piece_base(lg: Ledger, piece: str, exclude: set[str] | frozenset[str] = frozenset(),
               repo: Path | None = None, commit: str | None = None) -> str | None:
    """The sha of _piece_base_record."""
    b = _piece_base_record(lg, piece, exclude, repo, commit)
    return None if b is None else b.sha


def _piece_base_record(lg: Ledger, piece: str, exclude: set[str] | frozenset[str] = frozenset(),
                       repo: Path | None = None, commit: str | None = None) -> PieceBase | None:
    """The newest guard base recorded for PIECE by a lead (orchestrator or human role) that is not in exclude (the
    implementers): the piece's implementer cannot choose the base its own guard is computed against, whatever name
    its runs are recorded under. With repo, None when that record's commit is not in the repository (recorded from
    another clone, pruned); with commit as well, None when the commit is that base or behind it, which would leave
    the guard empty. Older records do not stand in for an unusable newest one: the lead records again."""
    from ..core.ledger import DECIDERS

    for b in _piece_bases(lg, piece):
        if b.author in exclude or b.role not in DECIDERS:
            continue
        if repo is not None:
            if _git(repo, "cat-file", "-e", f"{b.sha}^{{commit}}", check=False).returncode != 0:
                return None
            if commit is not None and _git(repo, "merge-base", "--is-ancestor", commit, b.sha,
                                           check=False).returncode == 0:
                return None
        return b
    return None


def guard_base_ref(repo: Path, explicit: str | None = None, lg: Ledger | None = None, piece: str | None = None,
                   exclude: set[str] | frozenset[str] = frozenset(), commit: str | None = None) -> GuardBase:
    """The base a piece's guard is computed against, the one order every run uses: the base given on the command
    line (check verify --base), the piece's recorded base (piece_base, read when lg and piece are given, and usable
    for commit), [guard] base in config.toml, origin/main."""
    if explicit:
        return GuardBase(explicit, "cli", explicit)
    if lg is not None and piece is not None and (b := _piece_base_record(lg, piece, exclude, repo, commit)) is not None:
        return GuardBase(b.sha, "piece", b.ref)
    if ref := localcfg.load(repo).guard_base:
        return GuardBase(ref, "config", ref)
    return GuardBase(DEFAULT_BASE, "default", DEFAULT_BASE)


def read_base(repo: Path, ref: str, commit: str, pin: Callable[[], Pin | None] | None = None,
              source: str = "default", label: str | None = None) -> Base:
    """The checks a commit is verified against: the config.toml committed at the merge-base of ref and commit, or,
    when it has none, the pin that pin() finds (T01). source: where ref came from (guard_base_ref); label: the name
    Base.ref shows for it (default ref)."""
    sha = resolve_commit(repo, ref)
    shown = label or ref
    mb = _git(repo, "merge-base", sha, commit, check=False).stdout.strip()
    if not mb:
        raise BenchbookError(f"{commit[:12]} has no common ancestor with the base {ref}")
    try:
        found = config_at(repo, mb)
    except _Unreadable as e:
        raise BenchbookError(f"the base's declarations are unreadable: {e}") from e
    if found is None and pin is not None and (p := pin()) is not None:
        from ..core.ids import short

        return Base(shown, sha, mb, f"pin {short('claim', p.id)}", p.checks, p.guard_paths or list(DEFAULT_GUARD_PATHS),
                    bool(p.guard_paths), "pin", p.id, p.sha256, parse_verify(p.verify, f"pin {short('claim', p.id)}"),
                    p.piece, source)
    if found is None:
        raise BenchbookError(f"no .benchbook/config.toml at the merge-base {mb[:12]} of {ref} and {commit[:12]}, and "
                             f"no checks pinned in the ledger: commit the [checks] declarations to {ref}, or pin them "
                             "(benchbook check pin [PIECE])")
    data, rel = found
    where = f"{rel} at {mb[:12]}"
    checks = parse_checks(data.get("checks"), where)
    if not checks:
        raise BenchbookError(f"{where} declares no [checks.<name>]: commit the declarations to {ref} first")
    paths, _ = parse_guard(data.get("guard"), where)
    return Base(shown, sha, mb, rel, checks, paths or list(DEFAULT_GUARD_PATHS), bool(paths),
                prep=parse_verify(data.get("verify"), where), base_source=source)
