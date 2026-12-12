"""`benchbook report`: the results summary of one scope as a Markdown or a single offline HTML file (docs/report.md).

Only the fields listed here are written: the summary's numbers, record ids, agent names, the scope and the project's
goal, claim statements, short decision explanations, and Git hashes. Raw experiment configuration is private.
Free text passes through scrub() for common path and URL patterns and is escaped for the format. The HTML has
no script or remote assets, so it opens offline."""
from __future__ import annotations

import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Any

from .core.results import Results, Scope, first_sentence, fmt
from .errors import BenchbookError

FORMATS = {"markdown": ".md", "html": ".html"}
SUFFIXES = {".md": "markdown", ".markdown": "markdown", ".html": "html", ".htm": "html"}
DOCS = "https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md#observed-and-verified-results"
_PATH = re.compile(r"(?<![\w./])(?:~/|/(?!/)|[A-Za-z]:[\\/]|\\\\)[^\s'\"<>|,;)]*")
_LOCAL_URL = re.compile(r"\bhttps?://(?:localhost|127\.\d+\.\d+\.\d+|\[::1\]|0\.0\.0\.0)"
                        r"(?=[:/\s'\"<>]|$)[^\s'\"<>]*", re.I)
_DATABASE_URL = re.compile(r"\b(?:postgres(?:ql)?|mysql|mariadb|sqlite|redis(?:s)?|mongodb(?:\+srv)?)"
                           r"(?:\+[a-z0-9_]+)?://[^\s'\"<>]*", re.I)
_CRED_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/@'\"<>]+@[^\s'\"<>]*", re.I)
_GIT_HASH = re.compile(r"[a-f0-9]{7,64}", re.I)


def scrub(text: str | None) -> str:
    """Mask common path and URL patterns in text that the report intentionally includes."""
    if not text:
        return ""
    text = _DATABASE_URL.sub("(database URL)", text)
    text = _LOCAL_URL.sub("(local URL)", _CRED_URL.sub("(url with credentials)", text))
    return _PATH.sub(lambda match: "(path)" if match.group() != "/" else "/", text)


def git_ref(value: str | None) -> str:
    """Only a Git hash is suitable for export. code_ref also accepts arbitrary text."""
    return value if value and _GIT_HASH.fullmatch(value) else "unavailable"


def format_for(path: Path, given: str | None = None) -> str:
    if given is not None:
        if given not in FORMATS:
            raise BenchbookError(f"--format must be one of {', '.join(FORMATS)}; got {given!r}")
        return given
    try:
        return SUFFIXES[path.suffix.lower()]
    except KeyError:
        raise BenchbookError(f"cannot tell the format of {path.name}: name it .md or .html") from None


def check_target(path: Path, force: bool) -> Path:
    """The absolute path to write, checked before anything runs: its folder exists, and an existing file is replaced
    only with force."""
    path = path.expanduser().absolute()
    if not path.parent.is_dir():
        raise BenchbookError(f"{path.parent} is not a folder")
    _target_mode(path, force)
    return path


def _target_mode(path: Path, force: bool) -> int:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return 0o600
    if not stat.S_ISREG(mode):
        raise BenchbookError(f"{path} is not a regular file")
    if not force:
        raise BenchbookError(f"{path} exists; pass --force to replace it")
    return stat.S_IMODE(mode) & 0o600


def write(path: Path, text: str, force: bool) -> int:
    """Publish a complete file atomically. Without force, even a concurrent writer wins over replacement."""
    path = check_target(path, force)
    data = text.encode("utf-8")
    try:
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, _target_mode(path, force))
            if force:
                os.replace(tmp, path)
            else:
                try:
                    os.link(tmp, path)
                except FileExistsError as e:
                    raise BenchbookError(f"{path} exists; pass --force to replace it") from e
        finally:
            Path(tmp).unlink(missing_ok=True)
    except OSError as e:
        raise BenchbookError(f"cannot write report {path}: {e.strerror}") from e
    return len(data)


# ------------------------------------------------------------------ markdown

def md(text: Any) -> str:
    """Text for a Markdown paragraph or table cell: one line, with Markdown and HTML syntax escaped."""
    s = " ".join(scrub(str(text)).split())
    s = s.replace("\\", "\\\\")
    for ch in "`*_[]<>|#!~{}":
        s = s.replace(ch, "\\" + ch)
    return s


def _limits(simulation: bool) -> list[str]:
    out = []
    if simulation:
        out.append("These values come from a scripted simulation (benchbook demo): no model was called and no "
                   "experiment ran.")
    out += ["Best observed is one run; one run can be lucky.",
            "A verified improvement means that the runs named in its decision met the rerun rule against the "
            "baseline that decision named: it does not show that the result holds on other data, hardware or code.",
            "The numbers are the ones the decisions stored when they were made; a decision is not judged again here.",
            "This report shows one scope; other partitions of the project are not compared with it."]
    return out


def markdown(res: Results, s: Scope, simulation: bool = False) -> str:
    L: list[str] = []
    L.append(f"# benchbook results: {md(res.project)}")
    L.append("")
    if simulation:
        L += ["> **Simulation · scripted workers · no model calls**", ""]
    L.append(f"Generated {res.taken_at.isoformat(timespec='seconds')} by benchbook {md(res.version)}. "
             f"Scope: **{md(s.label)}**. Metric: {md(res.metric or 'none')} "
             f"({'higher' if res.direction == 'max' else 'lower'} is better).")
    L.append("")
    L.append(f"Goal: {md(res.goal)}")
    L.append("")
    r = s.runs
    L.append(f"{r.total} runs: {r.ok} ok, {r.failed} failed, {r.invalidated} of them invalidated; "
             f"{r.duplicates_rejected} duplicate{'s' * (r.duplicates_rejected != 1)} refused and not stored.")
    L.append("")
    L.append("| | value | what it is |")
    L.append("|---|---:|---|")
    b, v = s.best_observed, s.best_verified
    if b:
        seed = f", seed {b.seed}" if b.seed is not None else ""
        L.append(f"| Best observed | {fmt(b.value)} | one run, `{b.id}` by {md(b.author)}{seed} |")
    else:
        L.append("| Best observed | — | no successful run yet |")
    if v:
        ind = f", independent reruns {fmt(v.rerun_mean)}" if v.rerun_mean is not None else ""
        spread = f" ± {fmt(v.std)}" if v.std is not None else ""
        L.append(f"| Best verified improvement | {fmt(v.mean)} | evidence mean{spread} of {v.n} runs{ind}; claim "
                 f"`{v.claim}`, decision `{v.decision}` |")
        eps = f", epsilon {v.epsilon:g}" if v.epsilon is not None else ""
        L.append(f"| Compared with when decided | {fmt(v.baseline)} | {md(v.baseline_text or '')}{md(eps)} |")
    else:
        L.append("| Best verified improvement | — | nothing verified by rerun against a baseline yet |")
    nb = s.next_baseline
    L.append(f"| Next run compared with | {fmt(nb.value)} | {md(nb.source)}, epsilon {nb.epsilon:g} |")
    L.append("")
    st = s.observed_status
    if st is not None and st.state != "verified":
        L += ["## Why the best observed run is not the verified one", "",
              md(first_sentence(st.detail, 400)) + (f" (`{st.claim}`)" if st.claim else ""), ""]
    if s.higher_invalidated:
        L += [f"A better run, `{s.higher_invalidated.id}` ({fmt(s.higher_invalidated.value)}), was invalidated "
              "and is not counted.", ""]
    for x in s.excluded:
        L += [f"Verified but not ranked: `{x.claim}`, {md(x.reason)}.", ""]
    if v:
        L += ["## The verified runs", "", "| run | author | seed | value | |", "|---|---|---:|---:|---|"]
        for e in v.evidence:
            L.append(f"| `{e.id}` | {md(e.author)} | {'' if e.seed is None else e.seed} | {fmt(e.value)} | "
                     f"{'original' if e.original else 'rerun'} |")
        L += ["", f"Claim: {md(v.statement)}", "", f"Git revision: {git_ref(v.code_ref)}", ""]
    if s.judgements:
        L += ["## Decisions in this scope", "", "| claim | status | mean / independent | decision | statement |",
              "|---|---|---|---|---|"]
        for j in s.judgements:
            means = "" if j.mean is None else fmt(j.mean) + ("" if j.rerun_mean is None else f" / {fmt(j.rerun_mean)}")
            why = f" — {md(first_sentence(j.rationale, 200))}" if j.status in ("refuted", "inconclusive") else ""
            L.append(f"| `{j.claim}` | {md(j.status)} | {means} | `{j.decision or ''}` | {md(j.statement)}{why} |")
        L.append("")
    L += ["## Limits", ""] + [f"- {x}" for x in _limits(simulation)] + [""]
    L += [f"How these numbers are defined: {DOCS}", ""]
    return "\n".join(L)


# ------------------------------------------------------------------ html

def html(res: Results, s: Scope, simulation: bool = False) -> str:
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    from markupsafe import Markup

    from .web import chart

    env = Environment(loader=FileSystemLoader(Path(__file__).parent / "web" / "templates"),
                      autoescape=select_autoescape(default=True))
    env.filters["num"] = fmt
    env.filters["scrub"] = scrub
    env.filters["sentence"] = first_sentence
    env.filters["git_ref"] = git_ref
    css = (Path(__file__).parent / "web" / "static" / "report.css").read_text(encoding="utf-8")
    svg = chart.svg(s.chart, res.direction, scrub(res.metric))
    return env.get_template("report.html").render(
        res=res, s=s, simulation=simulation, css=Markup(css),  # noqa: S704 (our own file)
        chart_svg=Markup(svg),  # noqa: S704 (ids and numbers only, escaped)
        legend=chart.LEGEND, limits=_limits(simulation), docs=DOCS)


def render(res: Results, s: Scope, fmt_name: str, simulation: bool = False) -> str:
    return markdown(res, s, simulation) if fmt_name == "markdown" else html(res, s, simulation)
