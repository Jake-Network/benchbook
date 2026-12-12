"""`benchbook report`: the results summary of one scope as a Markdown or a single offline HTML file (docs/report.md).

Only the fields listed here are written: the summary's numbers, record ids, agent names, the scope and the project's
goal, claim statements, the first sentence of each decision's rationale, and the configuration and code reference
of the verified runs. No notes, metrics besides the primary one, artifacts, logs, prompts, settings, environment or
connection strings. Text written by agents passes through scrub(), which replaces absolute paths, local URLs and URLs
with credentials, and drops configuration values under secret-looking keys, and is escaped for the format. The HTML has
no script and no remote resource (a Content-Security-Policy forbids loading any), so it opens offline."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .core.results import Results, Scope, first_sentence, fmt
from .errors import BenchbookError

FORMATS = {"markdown": ".md", "html": ".html"}
SUFFIXES = {".md": "markdown", ".markdown": "markdown", ".html": "html", ".htm": "html"}
DOCS = "https://github.com/Jake-Network/benchbook/blob/main/docs/concepts.md#observed-and-verified-results"
# a key that names a password, token, cookie or session, or ends in "key" (api_key, hf_key, access-key, apikey)
_SECRET_KEY = re.compile(r"pass|secret|token|credential|auth|private|cookie|session|key$|key[_.-]", re.I)
_PATH = re.compile(r"(?<![\w.])(?:~/|/(?:home|Users|tmp|var|mnt|root|opt|srv|private|data|workspace)/|[A-Za-z]:\\)"
                   r"[^\s'\"<>|,;)]*")
_LOCAL_URL = re.compile(r"\bhttps?://(?:localhost|127\.\d+\.\d+\.\d+|\[::1\]|0\.0\.0\.0)(?::\d+)?[^\s'\"<>]*", re.I)
_CRED_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/@'\"<>]+@[^\s'\"<>]*", re.I)
CONFIG_KEYS = 30
VALUE_MAX = 80


def scrub(text: str | None) -> str:
    """Agent-written text without absolute paths, URLs that carry a user and password, or local URLs (which GitHub
    would turn into links that lead nowhere)."""
    if not text:
        return ""
    text = _LOCAL_URL.sub("(local URL)", _CRED_URL.sub("(url with credentials)", text))
    return _PATH.sub("(path)", text)


def _withhold(v: Any) -> Any:
    """v with the value under every secret-looking key replaced, at any depth."""
    if isinstance(v, dict):
        return {k: "(withheld)" if _SECRET_KEY.search(str(k)) else _withhold(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_withhold(x) for x in v]
    return v


def config_items(cfg: dict[str, Any]) -> list[tuple[str, str]]:
    """The configuration as (key, value) text: values under secret-looking keys withheld at any depth, the rest
    scrubbed and shortened."""
    out = []
    for k in sorted(cfg)[:CONFIG_KEYS]:
        v = _withhold(cfg[k])
        if _SECRET_KEY.search(k):
            text = "(withheld)"
        else:
            raw = json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, (dict, list)) else str(v)
            text = scrub(raw)
            text = text if len(text) <= VALUE_MAX else text[: VALUE_MAX - 1] + "…"
        out.append((scrub(str(k))[:VALUE_MAX], text))
    if len(cfg) > CONFIG_KEYS:
        out.append(("…", f"{len(cfg) - CONFIG_KEYS} more keys"))
    return out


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
    if path.is_dir():
        raise BenchbookError(f"{path} is a folder")
    if path.exists() and not force:
        raise BenchbookError(f"{path} exists; pass --force to replace it")
    return path


def write(path: Path, text: str, force: bool) -> int:
    """Write text to path through a temporary file in the same folder, so a failed write leaves an existing file as
    it was. Returns the bytes written."""
    path = check_target(path, force)
    data = text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        if not force and path.exists():  # appeared since the check
            raise BenchbookError(f"{path} exists; pass --force to replace it")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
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
        L.append(f"| Best verified improvement | {fmt(v.mean)} | evidence mean of {v.n} runs{ind}; claim "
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
        L += [f"A higher run, `{s.higher_invalidated.id}` ({fmt(s.higher_invalidated.value)}), was invalidated "
              "and is not counted.", ""]
    for x in s.excluded:
        L += [f"Verified but not ranked: `{x.claim}`, {md(x.reason)}.", ""]
    if v:
        L += ["## The verified runs", "", "| run | author | seed | value | |", "|---|---|---:|---:|---|"]
        for e in v.evidence:
            L.append(f"| `{e.id}` | {md(e.author)} | {'' if e.seed is None else e.seed} | {fmt(e.value)} | "
                     f"{'original' if e.original else 'rerun'} |")
        L += ["", f"Claim: {md(v.statement)}", "", "Configuration and code (to reproduce):", ""]
        L += [f"- {md(k)}: {md(val)}" for k, val in config_items(v.config)]
        L += [f"- code_ref: {md(v.code_ref or 'not recorded')}", ""]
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
    css = (Path(__file__).parent / "web" / "static" / "report.css").read_text(encoding="utf-8")
    svg = chart.svg(s.chart, res.direction, res.metric)
    return env.get_template("report.html").render(
        res=res, s=s, simulation=simulation, css=Markup(css),  # noqa: S704 (our own file)
        chart_svg=Markup(svg),  # noqa: S704 (ids and numbers only, escaped)
        legend=chart.LEGEND, limits=_limits(simulation),
        config=config_items(s.best_verified.config) if s.best_verified else [], docs=DOCS)


def render(res: Results, s: Scope, fmt_name: str, simulation: bool = False) -> str:
    return markdown(res, s, simulation) if fmt_name == "markdown" else html(res, s, simulation)
