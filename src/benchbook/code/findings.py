"""Out-of-scope findings in an implementer's final report (spec §8 P1, docs/code-findings.md).

When .benchbook/config.toml sets [report] out_of_scope_heading, the result-capture hook (hooks.process) reads the
section of the subagent's final report under that heading and records one observation claim per top-level list
item, tagged out-of-scope. The parsing here is standard library only and pure; capture() does the ledger writes and
runs where the hook already writes, in the detached processor, never in the hook process itself.

Section: a markdown heading of any level, or a line that is bold as a whole, whose text is the configured heading
(compared after NFKC, case folding, whitespace collapse and dropping a trailing colon). A heading section ends at the
next heading of the same or a higher level; a bold-line section at the next heading of any level or the next bold
line. A thematic break (---) ends both. Every matching section in the report is read.

One line: outside a section, a line "<heading>: <text>" (optionally a list item, optionally bold) is one finding
whose text is what follows the colon (T05: the report formats seen in the field).

Items: each top-level list item (-, *, + or 1. / 1)) is one finding: its first paragraph is the finding's text;
nested items and indented paragraphs under it are its details. Lines inside fenced code blocks never start or end
anything. The completion lines that close an implementer's report (`piece: <slug>`, `DONE <sha>`, read by
checks/verify_requests.py with DONE_LINE and PIECE_LINE) end a section too when they are no deeper than the section's
items, so they never join the last item; indented under an item, such a line is that item's text or detail. Empty
items and items that only say there is nothing ("none", "없음", "CSS 요청: 없습니다", ...) are not
findings (_is_nothing).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from ..core.dedup import normalize_statement

if TYPE_CHECKING:
    from ..core.ledger import Ledger

# Tags (docs/code-findings.md "Out-of-scope findings"): the brief and the PR summary select findings by these.
FINDING_TAG = "out-of-scope"
FILE_TAG = "file:"
PIECE_TAG = "piece:"
MOD_TAG = "mod:"  # lifted from the item's own text, never inferred from a path
CLAIM_KIND = "observation"
# Domain separator of the finding dedup hash, stored in claims.statement_hash: changing it would make a finding
# reported again after an upgrade a second claim.
FINDING_DOMAIN = b"benchbook:out-of-scope\0"
STATEMENT_MAX = 500
TEXT_MAX = 4000
MAX_FINDINGS = 100  # per report; a report is not a bulk import
MAX_PATHS = 10
REPORT_URI = "subagent-report:sha256:"  # the source row of a report that named findings
NOTHING = frozenset({"none", "n/a", "na", "nothing", "nothing found", "no findings", "없음", "해당 없음", "없습니다",
                     "발견 없음", "특이 사항 없음", "특이사항 없음"})
# File names without a directory count only with one of these extensions: "hooks.process" or "os.path" is code, not a
# file, while "hooks.py" is a file.
KNOWN_EXT = frozenset("""
    py pyi ipynb ts tsx js jsx mjs cjs go rs java kt kts rb php c h cc cpp cxx hpp cs swift scala sql sh bash zsh
    toml yaml yml json jsonl md rst txt ini cfg conf lock html htm css scss sass less vue svelte proto graphql gql
    tf xml gradle mk env csv tsv
""".split())

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_BOLD = re.compile(r"^ {0,3}(\*\*|__)(?=\S)(.+?)(?<=\S)\1[ \t]*[:：]?[ \t]*$")
_BREAK = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_ITEM = re.compile(r"^([ \t]*)([-*+]|\d{1,9}[.)])(?:[ \t]+(.*))?$")
_CHECKBOX = re.compile(r"^\[[ xX]\][ \t]+")
_TICKED = re.compile(r"`([^`\n]+)`")
_BARE = re.compile(r"(?<![A-Za-z0-9_./:@~-])(?:/|\.{1,2}/)?\.?[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_.-]*)*")
_PATH = re.compile(r"(?:/|\.{1,2}/)?\.?[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_.-]*)*")
_LINE_SUFFIX = re.compile(r"(?::\d+(?:[:-]\d+)?|#L\d+(?:-L?\d+)?)$")
_EXT = re.compile(r"\.([A-Za-z][A-Za-z0-9]{0,7})$")
_ONE_LINE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?(.+?)[:：][ \t]*(.*)$")
# The completion lines of an implementer's report. checks/verify_requests.py reads the reported commit and piece with
# them; _items ends a section at either, so a report's last finding never takes them in. Defined here, in a module
# the hook path imports without the database layer, so both readers share one pattern.
DONE_LINE = re.compile(r"(?m)^\s*DONE[ \t]+([0-9a-fA-F]{7,40})[ \t]*$")
PIECE_LINE = re.compile(r"(?im)^[ \t]*piece:[ \t]*(\S+)[ \t]*$")
# The approach the implementer names in the footer (usage check 2026-12-19 §1.7): the hook's re-run records it as
# config.approach, as `check run --approach` does, since a delegated implementer never runs check verify itself.
APPROACH_LINE = re.compile(r"(?im)^[ \t]*approach:[ \t]*(\S+)[ \t]*$")


def _footer(line: str, top: int | None) -> bool:
    """A completion line that closes the report, not one indented into a list item's description: no deeper than the
    list items before it (top, their least indentation), at any indentation when there is no list."""
    return bool(DONE_LINE.fullmatch(line) or PIECE_LINE.fullmatch(line) or APPROACH_LINE.fullmatch(line)) and (
        top is None or _indent(line) <= top)


def footer_pieces(report: str, line_re: re.Pattern[str] = PIECE_LINE) -> list[str]:
    """The piece names a report's completion footer gives: the `piece:` lines _footer accepts, outside fenced code,
    with the list items before each tracked as _items tracks them (a heading starts afresh). The re-run hook
    (checks/verify_requests.py) reads the piece with it, so a `piece:` written into a finding's description is
    neither the reported piece nor the end of the out-of-scope section. line_re=APPROACH_LINE reads the `approach:`
    lines the same way."""
    out: list[str] = []
    top: int | None = None
    fence: str | None = None
    for line in report.splitlines():
        opening = _FENCE.match(line) if fence is None else None
        if fence is not None or opening is not None:
            if opening is not None:
                fence = opening.group(1)[0] * 3
            elif fence is not None and line.strip().startswith(fence):
                fence = None
            continue
        if _ATX.match(line):
            top = None
        elif _ITEM.match(line):
            top = _indent(line) if top is None else min(top, _indent(line))
        elif (m := line_re.fullmatch(line)) and _footer(line, top):
            out.append(m.group(1))
    return out


_MOD = re.compile(r"(?<![A-Za-z0-9_:/-])mod:([A-Za-z0-9](?:[A-Za-z0-9_.-]{0,62}[A-Za-z0-9_])?)")


@dataclass(frozen=True)
class Finding:
    text: str  # the item's first paragraph, markup kept, whitespace collapsed
    details: str  # nested items and paragraphs under it, one per line
    paths: tuple[str, ...]  # repository-relative paths it names, the item's own text first
    # every (path, the absolute path written or "" for a relative one) the text named, before paths dropped the
    # repeats: the same file can be named relative and absolute. An absolute path outside every root has no path
    # ("") here: the hook resolves it (hooks.repo_scope). Not part of the key.
    written: tuple[tuple[str, str], ...] = ()

    @property
    def file(self) -> str | None:
        return self.paths[0] if self.paths else None

    @property
    def key(self) -> str:
        return finding_hash(self.file, self.text)

    @property
    def modules(self) -> tuple[str, ...]:
        """mod:<name> tags the item names itself (the tag lead and workers already use for a module)."""
        return tuple(dict.fromkeys(MOD_TAG + m.group(1).lower() for m in _MOD.finditer(self.text)))

    @property
    def statement(self) -> str:
        return self.text if len(self.text) <= STATEMENT_MAX else self.text[:STATEMENT_MAX - 1] + "…"


def _label(s: str) -> str:
    """A heading's text as compared with the configured one: "**Out of scope:**", "Out of scope:" and "out of
    scope" are the same heading."""
    s = unicodedata.normalize("NFKC", s).strip()
    for _ in range(2):  # "**Out of scope:**" and "**Out of scope**:"
        s = s.rstrip(":").strip()
        for mark in ("**", "__", "*", "_"):
            if len(s) > 2 * len(mark) and s.startswith(mark) and s.endswith(mark):
                s = s[len(mark):-len(mark)].strip()
                break
    return " ".join(s.rstrip(":").casefold().split())


_SENTENCE_END = re.compile(r"[.!?]\s|。")


def _is_nothing(sentence: str) -> bool:
    """An item that only says there is nothing: "없음", or "<label>: <nothing>" ("CSS와 shell 요청: 없습니다.",
    "src/a.py:12: none"). The last colon splits, so a file:line before it stays in the label, and "없음: 테스트가
    깨진다" is a finding. A label holding a sentence end ("A: 버그. B: 없음") holds a finding too, so it stays."""
    if normalize_finding(sentence) in NOTHING:
        return True
    cut = max(sentence.rfind(":"), sentence.rfind("："))
    return cut >= 0 and normalize_finding(sentence[cut + 1:]) in NOTHING and not _SENTENCE_END.search(sentence[:cut])


def normalize_finding(text: str) -> str:
    """The sentence half of the dedup key: inline code and bold markers dropped, then the statement normalisation
    the ledger uses for every claim (NFKC, lower case, whitespace collapsed, punctuation at both ends dropped)."""
    return normalize_statement(text.replace("`", "").replace("**", ""))


def finding_hash(file: str | None, text: str) -> str:
    """Same file (or none) and same normalised sentence: same finding, whoever reported it."""
    raw = FINDING_DOMAIN + (file or "").encode("utf-8") + b"\0" + normalize_finding(text).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _indent(line: str) -> int:
    return len(line[:len(line) - len(line.lstrip(" \t"))].expandtabs(4))


def parse(report: str, heading: str, roots: Sequence[str] = ()) -> list[Finding]:
    """The findings under every section titled heading, in report order, one per distinct key. roots: folders an
    absolute path under which becomes relative to the longest one; any other absolute path is kept in written only.
    A relative path is taken as written, as relative to the repository root. The hook passes no roots and tags the
    paths from the files they name (hooks/repo_scope.py)."""
    if isinstance(roots, str):
        roots = (roots,)
    want = _label(heading)
    if not want:
        return []
    found: list[Finding] = []
    seen: set[str] = set()
    for text, details in _items(report.splitlines(), want):
        sentence = " ".join(text.split())
        if not sentence or _is_nothing(sentence):
            continue
        written = _paths(sentence, roots) or _paths(" ".join(details), roots)
        f = Finding(sentence, "\n".join(details), tuple(dict.fromkeys(p for p, _ in written if p)), written)
        if f.key not in seen:
            seen.add(f.key)
            found.append(f)
        if len(found) >= MAX_FINDINGS:
            break
    return found


def _items(lines: list[str], want: str) -> list[tuple[str, list[str]]]:
    """(first paragraph, detail lines) of each top-level item in the sections titled want."""
    out: list[tuple[str, list[str]]] = []
    section: tuple[str, int] | None = None  # ("atx", level) or ("bold", 0)
    fence: str | None = None
    top: int | None = None  # indentation of the section's top-level items
    item: tuple[list[str], list[str]] | None = None  # (text lines, details)
    in_text = False  # the next indented or lazy line continues the item's first paragraph

    def close() -> None:
        nonlocal item, in_text
        if item is not None:
            out.append((" ".join(item[0]), item[1]))
        item, in_text = None, False

    for line in lines:
        opening = _FENCE.match(line) if fence is None else None
        if fence is not None or opening is not None:
            if opening is not None:
                fence = opening.group(1)[0] * 3
            elif fence is not None and line.strip().startswith(fence):
                fence = None
            if section is not None and item is not None:
                item[1].append(line.strip())
                in_text = False
            continue
        atx = _ATX.match(line)
        bold = None if atx else _BOLD.match(line)
        if section is not None and (
                _BREAK.match(line) or _footer(line, top)
                or (atx is not None and (section[0] == "bold" or len(atx.group(1)) <= section[1]))
                or (bold is not None and section[0] == "bold")):
            close()
            section, top = None, None
        if section is None:
            if atx is not None and _label(atx.group(2) or "") == want:
                section = ("atx", len(atx.group(1)))
            elif bold is not None and _label(bold.group(2)) == want:
                section = ("bold", 0)
            elif atx is None and (one := _ONE_LINE.match(line.replace("**", "").replace("__", ""))) \
                    and _label(one.group(1)) == want and one.group(2).strip():
                out.append((one.group(2).strip(), []))
            continue
        if atx is not None or bold is not None:  # a sub-heading or a bold group label inside the section
            close()
            continue
        if not line.strip():
            in_text = False
            continue
        if m := _ITEM.match(line):
            ind = _indent(line)
            body = _CHECKBOX.sub("", (m.group(3) or "").strip())
            if top is None or ind <= top:
                close()
                top = ind if top is None else min(top, ind)
                item, in_text = ([body], []), True
            elif item is not None:
                item[1].append(f"{m.group(2)} {body}".rstrip())
                in_text = False
            continue
        if item is None:
            continue
        if in_text:
            item[0].append(line.strip())
        elif top is not None and _indent(line) > top:
            item[1].append(line.strip())
        else:
            close()  # a paragraph after the list
    close()
    return out


def _paths(text: str, roots: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """(repository-relative path, the absolute path written or "") of each path named in text, in order, up to
    MAX_PATHS distinct paths (docs/code-findings.md defines what counts as one). A path named twice, relative and
    absolute, is in it twice."""
    out: dict[tuple[str, str], None] = {}
    distinct: set[str] = set()
    ticked = [(m.group(1).strip(), True) for m in _TICKED.finditer(text)]
    bare = [(m.group(0), False) for m in _BARE.finditer(_TICKED.sub(" ", text))]
    for token, in_ticks in ticked + bare:
        found = _path(token, in_ticks, roots)
        if found is not None:
            name = found[0] or found[1]
            if name not in distinct and len(distinct) >= MAX_PATHS:
                break
            distinct.add(name)
            out[found] = None
    return tuple(out)


def under_roots(path: str, roots: Sequence[str]) -> tuple[str, str] | None:
    """(path relative to the root it lies under, that root) for an absolute path, taking the longest matching root:
    a worktree inside the main checkout (.claude/worktrees/<name>) is its own root. None outside every root."""
    best = ""
    for root in roots:
        base = root.rstrip("/")
        if base and path.startswith(base + "/") and len(base) > len(best):
            best = base
    return (path[len(best) + 1:], best) if best else None


def _path(token: str, in_ticks: bool, roots: Sequence[str]) -> tuple[str, str] | None:
    token = _LINE_SUFFIX.sub("", token.strip()).rstrip(".,;")
    if not token or not _PATH.fullmatch(token):
        return None
    last = token.rstrip("/").rsplit("/", 1)[-1]
    ext = _EXT.search(last)
    if "/" in token:
        if not (in_ticks or token.endswith("/") or ext):
            return None  # "and/or", "read/write"
    elif not (ext and ext.group(1).lower() in KNOWN_EXT and len(last) > len(ext.group(0))):
        return None
    absolute = ""
    if token.startswith("/"):
        inside = under_roots(token, roots)
        if inside is None:  # outside every root as written: the hook may still find it in the repository
            return ("", token) if ".." not in PurePosixPath(token).parts else None
        absolute, token = token, inside[0]
    parts = [p for p in PurePosixPath(token).parts if p not in (".", "", "/")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts) + ("/" if token.endswith("/") else ""), absolute


@dataclass
class Captured:
    findings: int = 0  # distinct findings in the report
    new: int = 0  # of those, claims this report created (the others got the report as evidence)
    claims: tuple[str, ...] = ()


def capture(lg: Ledger, report: str, heading: str, *, source: dict[str, Any], piece: str | None = None,
            roots: Sequence[str] = ()) -> Captured:
    """Record the report's findings: one observation claim per distinct finding, with the report itself as a
    source that supports each of them. A finding already in the ledger (same key) gets the report as evidence
    instead of a second claim, so the out-of-scope claims follow the distinct findings, not the reports.
    Idempotent: a retry of the same report finds its source, its claims and its links again."""
    return record(lg, parse(report, heading, roots), report, heading, source=source, piece=piece)


def record(lg: Ledger, found: list[Finding], report: str, heading: str, *, source: dict[str, Any],
           piece: str | None = None) -> Captured:
    """capture() for findings already parsed from report (the hook parses first to decide whether to record)."""
    return _record(lg, found, report, heading, source, piece)


def _record(lg: Ledger, found: list[Finding], report: str, heading: str, source: dict[str, Any],
            piece: str | None, *, locator: str | None = None) -> Captured:
    if not found:
        return Captured()
    sid = _report_source(lg, report, source, locator)
    out = Captured(findings=len(found))
    ids: list[str] = []
    for f in found:
        payload: dict[str, Any] = {"text": f.text[:TEXT_MAX], "heading": heading, "source": source}
        if f.details:
            payload["details"] = f.details[:TEXT_MAX]
        if f.file:
            payload["file"] = f.file
        if piece:
            payload["piece"] = piece
        tags = [FINDING_TAG, *([PIECE_TAG + piece] if piece else []), *f.modules, *(FILE_TAG + p for p in f.paths)]
        r = lg._propose_claim(CLAIM_KIND, f.statement, payload=payload, tags=tags,
                              evidence=[(f"s:{sid}", "supports")], _dedup_hash=f.key)
        out.new += r.duplicate_of is None
        ids.append(f"c:{str(r.id)[:8]}")
    out.claims = tuple(ids)
    return out


NOTED_HEADING = "Out of scope"


def record_noted(lg: Ledger, text: str, files: list[str], piece: str | None = None) -> Captured:
    """A finding the lead (or any agent) writes down itself: `benchbook finding add`. Recorded as a one-item report
    under NOTED_HEADING, so it has the same key, tags and dedup as one a worker's report named, with the note as its
    source."""
    from ..errors import ValidationFailed

    sentence = " ".join(text.split())
    if not sentence or _is_nothing(sentence):
        return Captured()
    explicit = []
    for file in files:
        path = PurePosixPath(file)
        if not path.parts or path.is_absolute() or ".." in path.parts or not file.isprintable():
            raise ValidationFailed([f"--file: expected a repository-relative path, got {file!r}"])
        explicit.append(path.as_posix() + ("/" if file.endswith("/") else ""))
    paths = tuple(dict.fromkeys((*(p for p, _ in _paths(sentence, ())), *explicit)))
    # The source retains any new explicit paths when the append-only claim already exists.
    locator = "\n".join(FILE_TAG + file for file in dict.fromkeys(explicit)) or None
    report = f"## {NOTED_HEADING}\n- {sentence}\n"
    if locator:
        report += f"\n{locator}\n"
    return _record(lg, [Finding(sentence, "", paths)], report, NOTED_HEADING, {"noted_by": lg.agent}, piece,
                   locator=locator)


def _report_source(lg: Ledger, report: str, source: dict[str, Any], locator: str | None) -> Any:
    """The report as a source row, keyed by its digest like the auto-captured note: the same text arriving through
    a second hook event, or a retry, finds the row again instead of counting as another report."""
    digest = hashlib.sha256(report.encode("utf-8")).hexdigest()
    uri = REPORT_URI + digest
    rows = lg.sql_internal("SELECT id FROM benchbook.sources WHERE project_id = %s AND uri = %s"
                           " ORDER BY created_at LIMIT 1", (lg.project_id, uri))
    if rows:
        return rows[0]["id"]
    if source.get("noted_by"):
        return lg.add_source(uri, title=f"finding noted by {source['noted_by']}"[:300], locator=locator, sha256=digest)
    who = ", ".join(f"{k} {source[k]}" for k in ("agent_type", "agent_id", "session_id") if source.get(k))
    return lg.add_source(uri, title=f"subagent final report ({who or 'unknown subagent'})"[:300], sha256=digest)
