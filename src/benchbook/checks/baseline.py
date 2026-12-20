"""The merge-base as a control: run its checks to tell a failure the commit introduced from one that was already there,
count the tests on both sides, and find passing runs of the piece elsewhere."""
from __future__ import annotations

import functools
import json
import os
import posixpath
import re
import shlex
import shutil
import threading
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import CheckSpec
from ..core.runner import Interrupted, forget_stopped, stop_commands
from . import rerun, signature
from .declarations import Base
from .gitrepo import _git
from .guard import Integrity
from .rerun import MAX_FAILED_SHOWN, CheckResult, Prepared, _signals_held

if TYPE_CHECKING:
    from ..core.ledger import Ledger

# ---------------------------------------------------------------------------------------------------- baseline (T03)

@dataclass
class BaseRun:
    """One check's result at the merge-base."""
    status: str
    signature: str | None
    failed: list[str]
    tests: int | None
    tsc_output: tuple[str, ...] = ()


def baseline(repo: Path, b: Base, specs: Sequence[CheckSpec],
             env: dict[str, str] | None = None) -> tuple[dict[str, BaseRun], BaseException | None]:
    """Run the reference checks now, using the same environment as the candidate."""
    prepared = Prepared()
    results, interrupted = rerun.run_checks(repo, b.merge_base, specs, env, b.prep, prepared)
    if interrupted is not None or prepared.error is not None:
        return {}, interrupted
    return {r.name: BaseRun(r.status, r.signature, [t for t, _ in r.failed_tests], r.tests, r.tsc_output)
            for r in results}, None


class BaseRuns:
    """One verification's runs at the merge-base, shared by T03 (classify_environment), T04 (count_tests, the early
    baseline) and W2 (base_attribution): each check runs there at most once per verification, and a base that could
    not be prepared is not tried again. A new one for each verification, the automatic re-run's retry included: no
    base result outlives the run that made it (DECISIONS.md, "No merge-base result is cached")."""

    def __init__(self) -> None:
        self.runs: dict[str, BaseRun] = {}
        self.unprepared = False

    def get(self, repo: Path, b: Base, specs: Sequence[CheckSpec],
            env: dict[str, str] | None) -> tuple[dict[str, BaseRun], BaseException | None]:
        """The base runs of specs, running those not run yet in this verification; {} for a check the base could not
        be prepared for."""
        missing = [s for s in specs if s.name not in self.runs]
        if missing and not self.unprepared:
            ran, interrupted = baseline(repo, b, missing, env)
            if interrupted is not None:
                return {}, interrupted
            self.unprepared = not ran  # [verify] failed at the base: says nothing, and would fail again
            self.runs.update(ran)
        return {s.name: self.runs[s.name] for s in specs if s.name in self.runs}, None


class EarlyBaseline:
    """[verify] parallel_baseline: count_tests's merge-base run, started in a thread beside the commit's checks. Its
    result is used only when count_tests would have run exactly these checks; otherwise it runs them as before."""

    def __init__(self, repo: Path, b: Base, specs: list[CheckSpec], env: dict[str, str] | None) -> None:
        self.names = [s.name for s in specs]
        self._box: dict[str, Any] = {}
        # Set when the run (and its worktree's removal) is over. Waiting on it, not on Thread.join or is_alive: before
        # Python 3.12 a signal that interrupts join can leave is_alive() False while the thread still runs.
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(repo, b, specs, env), daemon=True,
                                        name="benchbook-merge-base")
        self._thread.start()

    def _run(self, repo: Path, b: Base, specs: list[CheckSpec], env: dict[str, str] | None) -> None:
        try:
            self._box["value"] = baseline(repo, b, specs, env)
        except BaseException as e:  # noqa: BLE001 - handed to the caller
            self._box["error"] = e
        finally:
            self._done.set()

    def result(self) -> tuple[dict[str, BaseRun], BaseException | None]:
        """The run's result; an interruption while waiting for it (verify traps SIGTERM and SIGHUP while the run
        lives) stops the run and comes back as the run's interruption, as a sequential baseline's would."""
        try:
            while not self._done.wait(0.1):
                pass
        except (Interrupted, KeyboardInterrupt) as e:
            with _signals_held():
                self.stop()
            return {}, e
        if "error" in self._box:
            raise self._box["error"]
        return self._box["value"]  # type: ignore[no-any-return]

    def stop(self) -> None:
        """End the run if it is still going (its check's process group is killed) and wait for its cleanup."""
        ident = self._thread.ident
        if ident is not None and not self._done.is_set():
            stop_commands(ident)
            self._done.wait()
            forget_stopped(ident)


def count_tests(repo: Path, b: Base, results: list[CheckResult], integ: Integrity,
                env: dict[str, str] | None, early: EarlyBaseline | None = None,
                base_runs: BaseRuns | None = None) -> BaseException | None:
    """T04: the JUnit testcases that ran here and at the merge-base. Each JUnit check that reported a count is
    compared with its own merge-base run (integ.fewer_tests_in names those that ran fewer); tests_before and
    tests_after are the sums, for the record. Run only when guarded files changed; the merge-base runs come from
    the current environment. Returns an interruption of that run."""
    counted = [r for r in results if b.checks[r.name].junit and r.tests is not None]
    if not counted:
        return None
    base_runs = base_runs if base_runs is not None else BaseRuns()
    if early is not None and early.names == [r.name for r in counted]:
        runs, interrupted = early.result()
        if interrupted is None:
            base_runs.runs.update(runs)
    else:
        runs, interrupted = base_runs.get(repo, b, [b.checks[r.name] for r in counted], env)
    if interrupted is not None:
        return interrupted
    before = after = 0
    seen = False
    fewer = []
    for r in counted:
        was = runs[r.name].tests if r.name in runs else None
        if isinstance(was, int) and r.tests is not None:
            before, after, seen = before + was, after + r.tests, True
            if r.tests < was:
                fewer.append(r.name)
    if seen:
        integ.tests_before, integ.tests_after, integ.fewer_tests_in = before, after, fewer
    return None


def same_failure(r: CheckResult, base: BaseRun) -> bool:
    """Whether a failing check fails the same way at the merge-base: an equal signature element, or (JUnit) every
    test failing here fails there too."""
    if base.status not in ("fail", "timeout"):
        return False
    if r.signature and base.signature and r.signature == base.signature:
        return True
    mine = {t for t, _ in r.failed_tests}
    return bool(mine) and len(r.failed_tests) < MAX_FAILED_SHOWN and mine <= set(base.failed)


# metrics.base_attribution.checks (work order 6, W2): how each failing JUnit check of a failed re-run ran at the base
FAILS_AT_BASE = "fails_at_base"  # the same way (same_failure)
PASSES_AT_BASE = "passes_at_base"
FAILS_OTHERWISE_AT_BASE = "fails_otherwise_at_base"


def base_attribution(repo: Path, b: Base, results: list[CheckResult], env: dict[str, str] | None,
                     base_runs: BaseRuns | None = None) -> tuple[dict[str, Any] | None, BaseException | None]:
    """W2: run each failing JUnit check of a failed re-run once at the merge-base and say whether it fails there the
    same way (same_failure). Shown, never a verdict: a piece's goal tests fail at its base by design, so failing
    there too does not clear the piece (T03); it tells the lead that a stacked piece may only inherit its base's
    failure. Run for this re-run alone and kept in its metrics: a base result kept for later runs could hide a real
    regression once a service is back. Returns ({"merge_base", "source", "checks"} or None when there is nothing to
    say, the baseline run's interruption). base_runs: this verification's runs at the base, which T03 and T04 may
    have made already."""
    failing = [r for r in results if r.status in ("fail", "timeout") and r.name in b.checks and b.checks[r.name].junit]
    if not failing:
        return None, None
    runs, interrupted = (base_runs or BaseRuns()).get(repo, b, [b.checks[r.name] for r in failing], env)
    if interrupted is not None or not runs:  # not prepared at the base: that says nothing of the piece
        return None, interrupted
    out = {r.name: (FAILS_AT_BASE if same_failure(r, runs[r.name]) else
                    PASSES_AT_BASE if runs[r.name].status == "ok" else FAILS_OTHERWISE_AT_BASE)
           for r in failing if r.name in runs}
    return ({"merge_base": b.merge_base, "source": b.base_source, "checks": out} if out else None), None


# The checks an implementer's own clean run of PIECE at COMMIT passed (check run, the Bash hook: metrics.via): run
# by one of the piece's implementers (the attempt's author, or metrics.run_by, the agent type the Bash hook saw) and
# of the definition verify runs (metrics.check_definitions, CheckSpec.definition). A run without either says nothing
# about this check. A raw Bash pass of a JUnit check proves nothing (docs/claude-code.md) and is left out, as the
# completion gate does.
_PASSED_ELSEWHERE = (
    "SELECT DISTINCT c.key FROM benchbook.experiments_valid e,"
    " jsonb_each_text(CASE WHEN jsonb_typeof(e.metrics -> 'checks') = 'object' THEN e.metrics -> 'checks'"
    " ELSE '{}'::jsonb END) AS c(key, value)"
    " WHERE e.project_id = %s AND e.config ->> 'piece' = %s AND e.code_ref = %s AND e.run_status = 'ok'"
    " AND e.metrics ->> 'via' IS NOT NULL AND e.metrics -> 'worktree_dirty' IS DISTINCT FROM 'true'::jsonb"
    " AND c.value = 'ok' AND (c.key <> ALL(%s::text[]) OR e.metrics ->> 'via' IS DISTINCT FROM 'bash-hook')"
    " AND (e.author = ANY(%s::text[]) OR e.metrics ->> 'run_by' = ANY(%s::text[]))"
    " AND jsonb_typeof(e.metrics -> 'check_definitions') = 'object'"
    " AND e.metrics -> 'check_definitions' ->> c.key = %s::jsonb ->> c.key")


def passed_elsewhere(lg: Ledger, piece: str, commit: str, b: Base, implementers: Collection[str]) -> set[str]:
    """The checks of b that an implementer's own clean run of piece at commit passed, under b's definition."""
    if not implementers:
        return set()
    junit = [n for n, s in b.checks.items() if s.junit]
    who = sorted(implementers)
    defs = json.dumps({n: s.definition for n, s in b.checks.items()})
    return {str(r["key"]) for r in lg.sql_internal(_PASSED_ELSEWHERE, (lg.project_id, piece, commit, junit, who, who,
                                                                       defs))}


# tsc on an import of an image or a CSS module that nothing declares. Their types come from a .d.ts, which a framework
# may generate and git ignore (Next.js: next-env.d.ts): a clean worktree lacks them although the file itself is there.
# Not any stylesheet: ./button.css can be the module button.css.ts, which the piece may have to write.
_UNDECLARED = re.compile(r"(?P<file>\S.*?)\(\d+,\d+\): error TS2307: Cannot find module '(?P<asset>[^']+\."
                         r"(?:png|jpe?g|gif|svg|webp|avif|ico|bmp|module\.(?:css|scss|sass)))'"
                         r"(?: or its corresponding type declarations)?\.")
_BANNER = re.compile(r"[>$] (.*)")  # npm, pnpm, yarn and bun print the script's command
# The other lines such an output may have: script runners, and linters that found no error.
_HARMLESS = re.compile(r"yarn run v[\d.]+|info Visit https://yarnpkg\.com/\S* for documentation about this command\."
                       r"|error Command failed with exit code \d+\.|error: script \"[^\"]*\" exited with code \d+"
                       r"|ELIFECYCLE\s+Command failed with exit code \d+\.|Done in <time>\.?"
                       r"|[^\s:]+\.[cm]?[jt]sx?|\d+:\d+\s+[Ww]arning:?\s.*"  # eslint: a file, then its warnings
                       r"|✖ \d+ problems? \(0 errors, \d+ warnings?\)|✔ No ESLint warnings or errors"
                       r"|Checking formatting\.\.\.|All matched files use Prettier code style!")
_TSC_STEP = re.compile(r"(?:(?:npx|bunx|yarn|pnpm(?: exec)?) )?tsc(?: .*)?")
# What runs the rest after a step failed: other shell operators than &&, and runners of several packages or scripts.
_GOES_ON = re.compile(r"[;|&\n]|\s(?:-ws|-r|-w|--(?:workspaces?|recursive|filter|parallel|continue|no-bail))\b|"
                      r"\b(?:run-[ps]|npm-run-all|concurrently|turbo|nx|lerna|workspaces)\b")
# Files that decide what an import finds, whatever file the error is in (typescript-config/base.json is one).
_RESOLUTION = re.compile(r"config|\.d\.(?:[^/]+\.)?[cm]?ts$|(?:^|/)(?:package(?:-lock)?\.json|npm-shrinkwrap\.json|"
                         r"pnpm-(?:lock|workspace)\.yaml|yarn\.lock|bun\.lockb?|\.npmrc|\.yarnrc\.yml)$", re.IGNORECASE)


# A tsc command known to use the tsconfig.json of its folder: another option, a file or a variable can change the paths.
_OWN_TSCONFIG = re.compile(r"(?:[a-z]+ )*tsc(?: --?(?:noemit|pretty|incremental|skiplibcheck)(?: (?:true|false))?"
                           r"| (?:-p|--?project) (?:\./?|(?:\./)?tsconfig\.json))*", re.IGNORECASE)


def _aliased(asset: str, folder: str, read: Callable[[str], str | None]) -> set[str]:
    """The files that compilerOptions.paths gives for a non-relative import, in the tsconfig.json that tsc finds from
    folder ("" or "web/"). Empty when that file does not settle it: the import may then be a package's, and a package
    that is not installed is work for the piece. read: a file's text at the merge-base, None when it has none."""
    while (text := read(folder + "tsconfig.json")) is None:
        if not folder:
            return set()
        folder = folder[:folder.rstrip("/").rfind("/") + 1]
    strings = r'("(?:\\.|[^"\\])*")'  # kept as they are: "@/*" opens no comment
    text = text.removeprefix(chr(0xFEFF))  # a byte order mark
    text = re.sub(strings + r"|//[^\n]*|/\*.*?\*/", lambda m: m[1] or "", text, flags=re.DOTALL)
    try:
        config = json.loads(re.sub(strings + r"|,(?=\s*[}\]])", lambda m: m[1] or "", text))
        options = config["compilerOptions"]
        if "extends" in config and "baseUrl" not in options:  # an inherited baseUrl moves the paths
            return set()
        base = posixpath.join(folder, options.get("baseUrl", "."))
        fits: dict[tuple[bool, int], list[str]] = {}
        for pattern, targets in options["paths"].items():
            before, star, after = pattern.partition("*")
            if asset == pattern or (star and len(asset) >= len(before + after) and asset.startswith(before)
                                    and asset.endswith(after)):
                middle = asset[len(before):len(asset) - len(after)] if star else ""
                fits.setdefault((not star, len(before)), [t.replace("*", middle, 1) if star else t for t in targets])
        # tsc takes one pattern: the exact one, else the first with the longest text before its *
        return {posixpath.normpath(posixpath.join(base, t)) for t in fits[max(fits)]} if fits else set()
    except (ValueError, KeyError, TypeError, AttributeError):  # not the shape of a tsconfig.json
        return set()


def _stopped_at_tsc(cmd: str, output: Collection[str]) -> str | None:
    """The tsc command, when tsc, which printed errors, is the step that failed the check: it is a step of its own, and
    the command and every script it ran join their steps with && alone, so a step that failed without a word stopped it
    before."""
    commands = [cmd, *(m[1] for line in output if (m := _BANNER.fullmatch(line)))]
    if any(_GOES_ON.search(c.replace("&&", " ")) for c in commands):
        return None
    steps = [step.strip() for c in commands for step in c.split("&&") if _TSC_STEP.fullmatch(step.strip())]
    return steps[0] if len(steps) == 1 else None


def lacks_only_declarations(r: CheckResult, cmd: str, own: Collection[str], tracked: Collection[str],
                            read: Callable[[str], str | None]) -> bool:
    """Whether a check failed at tsc, and only on imports of images and CSS modules that the merge-base has (tracked;
    read gives a file's text there), by a relative path or an alias of tsconfig.json: their type declarations are
    missing, so there is no file left for the piece to write. Every line of the output is
    accounted for, and the piece (own, the files it changed) touched neither the importing file, nor the imported one,
    nor one that decides what an import finds."""
    errors = []
    for line in r.tsc_output:
        if m := _UNDECLARED.fullmatch(line):
            errors.append((m["file"].replace("\\", "/"), m["asset"]))
        elif not _BANNER.fullmatch(line) and not _HARMLESS.fullmatch(line):
            return False
    tsc = _stopped_at_tsc(cmd, r.tsc_output)
    if not errors or not own or any(_RESOLUTION.search(p) for p in own) or tsc is None:
        return False
    for printed, asset in errors:
        seen = re.sub(r"^(?:\.\.?/)+", "", printed)  # tsc prints paths from its own folder
        importers = [p for p in tracked if p == seen or p.endswith("/" + seen)]
        if not importers:
            return False
        for importer in importers:  # several when packages have the same file: it has to hold for each
            if asset.startswith(("./", "../")):
                found = {posixpath.normpath(posixpath.join(posixpath.dirname(importer), asset))}
            elif not _OWN_TSCONFIG.fullmatch(tsc) or seen != printed:
                return False
            else:  # the rest of the importer's path is the folder tsc ran in
                found = _aliased(asset, importer.removesuffix(seen), read)
            if found.isdisjoint(tracked) or importer in own or not found.isdisjoint(own):
                return False
    return True


# The modules a check runs with python -m that only the machine provides: pytest, which init proposes as python -m
# pytest without a pyproject.toml. "No module named <other>" may name the module the piece was to write.
RUNNER_MODULES = frozenset({"pytest"})


def missing_program(r: CheckResult, cmd: str, path: str | None = None) -> bool:
    """The check is one simple command whose program is not on PATH, and the shell said so: exit 127, shutil.which
    finds nothing, and a line of the output is the shell's "<program>: not found" (dash) or "<program>: command not
    found" (bash) for the command's first word. The machine lacks it (python where only python3 is installed),
    whatever the piece did. Or the command is `python -m <module>` (python3, python3.12 too) for a module of
    RUNNER_MODULES, it exited 1, and Python's own "<python>: No module named <module>" is a line of the output: that
    python has no pytest, which is the machine's too. Not this, since the missing part may be the piece's to add: any
    other module (python -m mypkg.checks, which the repository may be the one to provide), a program named by a path
    (./scripts/test.sh), a program that exists and exits 127 itself (bash scripts/new.sh, npm test calling a missing
    binary), a builtin or keyword in front of the program (command bash scripts/new.sh, whose first word is not on
    PATH either, but the shell's message names the script), a compound command (cd sub && ./run.sh), and a PATH the
    command sets or a relative entry of the run's PATH (PATH=./bin cmd), which look in the repository."""
    if r.exit_code not in (1, 127) or re.search(r"&&|\|\||[;|&`<>]|\$\(", cmd):
        return False
    try:
        words = shlex.split(cmd)
    except ValueError:
        return False
    assigned = [w for i, w in enumerate(words) if all(re.match(r"[A-Za-z_]\w*=", x) for x in words[:i + 1])]
    words = words[len(assigned):]
    # a PATH the command sets (PATH=./bin cmd) or a relative entry of the run's PATH looks in the repository, where
    # the missing program may be the piece's to add
    if any(a.startswith("PATH=") for a in assigned) or any(
            not os.path.isabs(d) for d in (path if path is not None else os.environ.get("PATH", "")).split(os.pathsep)):
        return False
    if r.exit_code == 1:
        if (len(words) < 3 or not re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", words[0]) or words[1] != "-m"
                or words[2] not in RUNNER_MODULES):
            return False
        no_module = re.compile(rf"^\S*{re.escape(words[0])}: No module named {re.escape(words[2])}$")
        return any(no_module.search(line.rstrip()) for line in r.tail.splitlines())
    if not words or "/" in words[0] or shutil.which(words[0], path=path) is not None:
        return False
    said = re.compile(rf"(?:^|: ){re.escape(words[0])}: (?:command )?not found$")
    return any(said.search(line.rstrip()) for line in r.tail.splitlines())


def classify_environment(repo: Path, b: Base, results: list[CheckResult], env: dict[str, str] | None,
                         elsewhere: set[str], own: Collection[str] = (), base_runs: BaseRuns | None = None
                         ) -> tuple[str | None, str | None, BaseException | None]:
    """T03: a failing check is an environment failure when it fails the same way at the merge-base, which is then
    re-run, and something says the piece did not cause or have to fix it: the implementer's own clean run of this
    commit passed it (elsewhere), its program is missing from the machine (missing_program), or only type
    declarations are missing (lacks_only_declarations) and the whole output is the merge-base's, line numbers included.
    Any other check that fails at the merge-base can do so by design (the piece's goal), whichever file its failure is
    in, and stays the piece's failure. Returns (the reason when every failing check is an environment failure, the
    merge-base's signature of those checks, an interruption of the baseline run)."""
    failing = [r for r in results if r.status in ("fail", "timeout")]
    path = (env or {}).get("PATH", os.environ.get("PATH"))
    missing = {r.name for r in failing if r.name in b.checks and missing_program(r, b.checks[r.name].cmd, path)}
    undeclared = [r for r in failing if r.name not in elsewhere and r.name not in missing]
    if not failing or not all(r.tsc_output for r in undeclared):
        return None, None, None
    if undeclared:
        tree = set(_git(repo, "ls-tree", "-r", "-z", "--name-only", "--full-tree", b.merge_base).stdout.split("\0"))

        @functools.cache  # asked for each error
        def read(path: str) -> str | None:
            return _git(repo, "show", f"{b.merge_base}:{path}").stdout if path in tree else None

        if not all(lacks_only_declarations(r, b.checks[r.name].cmd, own, tree, read) for r in undeclared):
            return None, None, None
    runs, interrupted = (base_runs or BaseRuns()).get(repo, b, [b.checks[r.name] for r in failing], env)
    for r in failing:
        r.environment = r.name in runs and same_failure(r, runs[r.name]) and (
            r.name in elsewhere or r.name in missing or r.tsc_output == runs[r.name].tsc_output)
    if interrupted is not None or not all(r.environment for r in failing):
        return None, None, interrupted
    names = ", ".join(r.name for r in failing)
    sig = signature.combine((r.name, runs[r.name].signature) for r in failing)
    parts = ([f"{', '.join(r.name for r in undeclared)}: image or CSS module imports without type declarations, in "
              "files the piece did not change; have [verify] copy or prepare provide the .d.ts, such as Next.js's "
              "next-env.d.ts"] if undeclared else [])
    parts += ([f"{', '.join(sorted(missing))}: the check's program is not on this machine's PATH, or its python "
               "lacks the module it runs; install it or change the check's cmd in .benchbook/config.toml"]
              if missing else [])
    why = f" ({'; '.join(parts)})" if parts else ""
    return (f"{names} {'fails' if len(failing) == 1 else 'fail'} the same way at the merge-base "
            f"{b.merge_base[:12]}{why}", sig, None)
