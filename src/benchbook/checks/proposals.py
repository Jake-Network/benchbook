"""The checks `benchbook init` proposes for a code project (T07): the test and lint commands a repository already
declares in a Makefile, pyproject.toml, package.json, go.mod or Cargo.toml (pytest for Python tests without a
pyproject.toml), with the guard paths of those languages, the base branch and what a clean worktree needs first
([verify]). Standard library only; nothing is run."""
from __future__ import annotations

import glob
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import tomllib
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.globs import escape, matching
from . import pytestcfg

NPM_DEFAULT_TEST = "no test specified"
PYTHON_TESTS = ("**/tests/**", "**/conftest.py", "**/test_*.py")


@dataclass
class Proposal:
    checks: dict[str, str] = field(default_factory=dict)  # name -> cmd (a pytest cmd carries --junitxml={junit})
    guard_paths: list[str] = field(default_factory=list)
    base: str | None = None
    found_in: list[str] = field(default_factory=list)
    prepare: str | None = None  # [verify]: what a clean worktree needs before the checks run
    notes: list[str] = field(default_factory=list)  # why something expected is not proposed, for init's output
    make_runs_node: bool = False  # a proposed Makefile target may need node_modules
    no_tests: str | None = None  # the note for a repository without tests, unless another file has a unit check
    services: Compose | None = None  # a compose file's services with ports: probes proposed as comments in [verify]

    def add(self, name: str, cmd: str, source: str) -> None:
        if name not in self.checks:
            self.checks[name] = cmd
            if source not in self.found_in:
                self.found_in.append(source)

    def guard(self, *paths: str) -> None:
        self.guard_paths += [p for p in paths if p not in self.guard_paths]

    def toml(self, present: Collection[str] = ()) -> str:
        """The tables to append to a config.toml that already has those named in present: TOML takes none twice."""
        out = []
        for name, cmd in self.checks.items():
            out += [f"[checks.{name}]", f"cmd = {json.dumps(cmd, ensure_ascii=False)}"]
            if "{junit}" in cmd:
                out.append("junit = true")
            out.append("")
        if "guard" not in present:
            out += ["[guard]", f"paths = {json.dumps([*self.guard_paths, '.benchbook/config.toml'])}"]
            if self.base:
                out.append(f"base = {json.dumps(self.base)}")
        if self.prepare and "verify" not in present:
            out += ["", "[verify]", f"prepare = {json.dumps(self.prepare)}"]
        if self.services is not None and "verify" not in present:
            out += ([] if self.prepare else ["", "[verify]"]) + self.services.comments(self.prepare)
        return "\n".join(out) + "\n"


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _dependencies(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(the requirements `uv run` installs, every requirement pyproject.toml names). uv run installs the project's
    dependencies and the default groups; the older tool.uv.dev-dependencies go with the dev group, though a group that
    includes dev does not get them."""
    def norm(name: object) -> str:
        return re.sub(r"[-_.]+", "-", str(name)).lower()

    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    uv = data.get("tool", {}).get("uv", {}) if isinstance(data.get("tool"), dict) else {}
    groups = data.get("dependency-groups") if isinstance(data.get("dependency-groups"), dict) else {}
    assert isinstance(project, dict) and isinstance(groups, dict)
    groups = {norm(name): items for name, items in groups.items()}
    legacy = uv.get("dev-dependencies") or [] if isinstance(uv, dict) else []

    def group(name: str, seen: tuple[str, ...] = ()) -> list[str]:
        out = []
        for item in groups.get(name) or []:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict) and (sub := norm(item.get("include-group") or "")) and sub not in seen:
                out += group(sub, (*seen, name))
        return out

    default = uv.get("default-groups", ["dev"]) if isinstance(uv, dict) else ["dev"]
    defaults = {*groups, "dev"} if default == "all" else {norm(name) for name in default}
    used = [*(project.get("dependencies") or []), *(legacy if "dev" in defaults else [])]
    for name in sorted(defaults):
        used += group(name)
    extras = project.get("optional-dependencies") or {}
    every = [*used, *legacy, *(d for name in groups for d in group(name)), *(d for ds in extras.values() for d in ds)]
    return [d for d in used if isinstance(d, str)], [d for d in every if isinstance(d, str)]


def _ruff(data: dict[str, Any]) -> str:
    """`ruff check` in a uv project: through uv run when the project installs ruff there, else uvx with the version
    pyproject.toml asks for (`uv run ruff` syncs the whole project first and then finds no ruff)."""
    def spec(deps: list[str]) -> str | None:
        return next((m[1].split(";")[0].replace(" ", "") for d in deps
                     if (m := re.match(r"ruff(?![\w.-])\s*(?:\[[^\]]*\])?(.*)", d.strip(), re.I))), None)

    used, every = _dependencies(data)
    if spec(used) is not None:
        return "uv run ruff check"
    tool = data.get("tool", {}).get("ruff", {})
    wanted = spec(every) or (str(tool.get("required-version") or "").replace(" ", "") if isinstance(tool, dict) else "")
    if m := re.fullmatch(r"={0,3}(\d[\w.]*)", wanted):
        return f"uvx ruff@{m[1]} check"
    return f"uvx --from {shlex.quote('ruff' + wanted)} ruff check" if wanted else "uvx ruff check"


# The files pytest reads instead of pyproject.toml's options (the .toml ones from pytest 9); tox.ini and setup.cfg come
# after it. They are not read here: with one of them the unit check is proposed.
PYTEST_CONFIGS = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")


def _missing_testpaths(root: Path) -> str | None:
    """The testpaths of the pytest config and its file when none of them exists (a release tree without its tests),
    unless the same config makes pytest collect files of other names (python_files, or a --doctest-... option in
    addopts), which _python_test_files does not count."""
    cfg = pytestcfg.find_on_disk(root)
    paths = cfg.args("testpaths") or []
    if (cfg.args("python_files") is not None
            or any(a.startswith("--doctest-") for a in cfg.args("addopts") or [])):
        return None
    return f"{', '.join(paths)} in {cfg.name}" if paths and not pytestcfg.testpaths_found(root, cfg) else None


def _python_cmd() -> str:
    """The interpreter of a pytest check with no runner (uv, poetry): python where it is on PATH now, else python3,
    which is all Debian, Ubuntu and macOS have outside a virtual environment. A check that cannot start (exit 127, or
    no pytest module for that python) is only ever an environment failure of the re-run, never a verified piece."""
    return "python3" if shutil.which("python") is None and shutil.which("python3") is not None else "python"


def _python_files(root: Path) -> list[str]:
    """The .py files git lists: tracked and untracked ones it does not ignore, read with -z since git quotes a path
    with non-ASCII characters (tests/한글/test_smoke.py) in its plain output."""
    p = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                        "*.py"], capture_output=True, text=True, encoding="utf-8", errors="surrogateescape")
    return [f for f in dict.fromkeys(p.stdout.split("\0")) if f]


def _python_test_files(root: Path) -> list[str]:
    """The test files pytest collects in the repository (pytestcfg.collected) among those git lists."""
    return pytestcfg.collected(root, _python_files(root), pytestcfg.find_on_disk(root))


def _pytest_runs_nothing(root: Path) -> str | None:
    """init's note when pytest would run no test here: the config pytest reads does not parse (pytest stops on it),
    when that file is pytest's own (pytest.ini and the like) or the repository has any Python file, since what the
    unreadable config would collect cannot be known; or the --ignore and --ignore-glob options of its addopts leave
    out every file it would collect without them (pytest collects nothing and exits 5). A check proposed then would
    fail on every commit."""
    cfg = pytestcfg.find_on_disk(root)
    paths, globs = pytestcfg.ignore_options(cfg)
    if not cfg.unreadable and not paths and not globs:
        return None
    files = _python_files(root)
    if cfg.unreadable:
        if cfg.name in pytestcfg.DEDICATED or files:
            return f"no unit check proposed: pytest cannot read {cfg.name} and stops there; fix it and run init again"
        return None
    if pytestcfg.collected(root, files, cfg):
        return None
    plain = pytestcfg.Config(cfg.name, {k: v for k, v in cfg.options.items() if k != "addopts"})
    if not pytestcfg.collected(root, files, plain):
        return None
    opts = " ".join([*(f"--ignore={p}" for p in paths), *(f"--ignore-glob={g}" for g in globs)])
    return f"no unit check proposed: the addopts of {cfg.name} ({opts}) leave out every test file pytest would collect"


def _python_guard(root: Path) -> list[str]:
    """The guard paths of Python tests: the usual ones, the python_files patterns of the pytest config (its default
    test_*.py and *_test.py otherwise) anywhere, as pytest matches them (_python_files_globs), and the config's
    testpaths, wildcards included: a folder whole, since its fixtures and helpers are test material too, and a file as
    itself. A file pytest collects now that none of those matches is added by its path (pytest matches a pattern with
    a folder against the absolute path, so a folder above the repository can match). The pytest config itself needs no
    guard path: check verify compares every file pytest may read as its config (guard.pytest_config_changed)."""
    cfg = pytestcfg.find_on_disk(root)
    patterns = cfg.args("python_files")
    files = [g for pat in (pytestcfg.DEFAULT_PYTHON_FILES if patterns is None else patterns)
             if pat and not pat.startswith("/") for g in _python_files_globs(pat)]
    tops = []
    for t in cfg.args("testpaths") or []:
        path = t.removeprefix("./").strip("/")
        if path in ("", ".") or os.path.isabs(t) or ".." in path.split("/"):
            continue
        found = [root / p for p in glob.glob(t, root_dir=root, recursive=True)]
        if any(p.is_file() for p in found):
            tops.append(path)
        if not found or any(p.is_dir() for p in found):
            tops.append(f"{path}/**")
    out = list(dict.fromkeys([*PYTHON_TESTS, *files, *tops]))
    collected = _python_test_files(root)
    covered = set(matching(collected, out))
    return out + [escape(f) for f in collected if f not in covered]


def _python_files_globs(pattern: str) -> list[str]:
    """Guard globs that match every repository path pytest matches with a python_files pattern (fnmatch_ex): one
    without a '/' against the file name, anywhere; one with a '/' against the path's end, where fnmatch's '*' and '?'
    also cross '/', so a segment holding one can stand for several: qa/*spec.py matches qa/nested/example_spec.py.
    Each such segment is taken as it is or opened to head*/**/*tail (what comes before its first wildcard and after
    its last), which matches more than pytest does, never less."""
    if "/" not in pattern:
        return [f"**/{pattern}"]
    options = []
    for seg in (s for s in pattern.split("/") if s):
        wild = [i for i, c in enumerate(seg) if c in "*?"]
        options.append([seg, f"{seg[:wild[0]]}*/**/*{seg[wild[-1] + 1:]}"] if wild else [seg])
    return ["**/" + "/".join(c) for c in itertools.product(*options)]


def _has_python_tests(root: Path) -> bool:
    """A test file anywhere in the repository that pytest collects (_python_test_files)."""
    return bool(_python_test_files(root))


# The files that make a repository without pyproject.toml a Python project, in the order init names them
PYTHON_PROJECT_FILES = ("setup.py", "setup.cfg", "requirements.txt", "tox.ini", *PYTEST_CONFIGS)


def _python_without_pyproject(root: Path, prop: Proposal) -> None:
    """A repository without a pyproject.toml (setup.py, setup.cfg, requirements.txt, tox.ini or a pytest config, or
    test files alone) that has Python tests: pytest, named after the file that says so. It comes after the other
    languages' files, which say more about how the tests run: a Node repository with a Python script named test_*.py
    keeps its npm test."""
    if "unit" in prop.checks or _read(root / "pyproject.toml"):
        return
    if why := _pytest_runs_nothing(root):
        prop.no_tests = why
        return
    files = _python_test_files(root)
    project = next((name for name in PYTHON_PROJECT_FILES if (root / name).is_file()), None)
    # only files pytest collects count: a tests folder it does not collect from (outside testpaths, or of other
    # names than python_files) would make it collect nothing and exit 5 on every commit
    if project and files:
        source = project
    elif files:  # the folder of the first test file, or the file itself at the root
        source = f"{Path(files[0]).parent.as_posix()}/" if "/" in files[0] else files[0]
    else:
        return
    prop.add("unit", f"{_python_cmd()} -m pytest -q --junitxml={{junit}}", source)
    prop.guard(*_python_guard(root))


def _python(root: Path, prop: Proposal) -> None:
    text = _read(root / "pyproject.toml")
    if not text:
        return
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError:  # pytest stops on it too
        prop.no_tests = "no unit or lint check proposed from pyproject.toml: it does not parse as TOML"
        return
    uv = (root / "uv.lock").is_file()
    run = "uv run " if uv else "poetry run " if (root / "poetry.lock").is_file() else ""
    own_config = any((root / name).is_file() for name in PYTEST_CONFIGS)
    has_tests = own_config or (root / "tests").is_dir() or any(root.glob("test_*.py"))
    if why := _pytest_runs_nothing(root):
        prop.no_tests = why
    elif not own_config and (missing := _missing_testpaths(root)) and not _has_python_tests(root):
        prop.no_tests = (f"no unit check proposed: pytest's testpaths ({missing}) does "
                         "not exist here, and there is no other test file")
    elif "pytest" in text or ("pytest" in data.get("tool", {})) or has_tests:
        prop.add("unit", f"{run or _python_cmd() + ' -m '}pytest -q --junitxml={{junit}}", "pyproject.toml")
        prop.guard(*_python_guard(root))
    if "ruff" in text:
        prop.add("lint", _ruff(data) if uv else f"{run}ruff check", "pyproject.toml")


# Files that decide which JavaScript tests run and how. Their folders count whole: a setup file is there too.
NODE_TEST_FOLDERS = ("tests", "test", "e2e")
NODE_TEST_CONFIGS = ("vitest.config.*", "vitest.workspace.*", "vitest.setup.*", "jest.config.*", "jest.setup.*",
                     "playwright.config.*")


def _node_install(root: Path) -> tuple[str, str | None]:
    """(the package manager, the command that installs what its lockfile says in a clean worktree). Such a worktree has
    only the lockfiles git tracks, so an untracked one names the package manager only when there is no other."""
    classic = "# yarn lockfile v1" in _read(root / "yarn.lock")  # Yarn 1 does not know --immutable
    locks = [(lock, pm, install) for lock, pm, install in (
            ("pnpm-lock.yaml", "pnpm", "pnpm install --frozen-lockfile"),
            ("yarn.lock", "yarn", f"yarn install {'--frozen-lockfile' if classic else '--immutable'}"),
            ("bun.lock", "bun", "bun install --frozen-lockfile"), ("bun.lockb", "bun", "bun install --frozen-lockfile"),
            ("package-lock.json", "npm", "npm ci"), ("npm-shrinkwrap.json", "npm", "npm ci"))
        if (root / lock).is_file()]
    for lock, pm, install in locks:
        if _tracked(root, lock):
            return pm, install
    return locks[0][1] if locks else "npm", None


def _node(root: Path, prop: Proposal) -> None:
    text = _read(root / "package.json")
    if not text:  # a lockfile alone is a leftover: its install command fails
        return
    try:
        package = json.loads(text)
        scripts = package.get("scripts") or {}
    except (ValueError, AttributeError):
        return
    if not isinstance(scripts, dict):
        return
    pm, install = _node_install(root)
    before = dict(prop.checks)
    test = scripts.get("test")
    tested = isinstance(test, str) and bool(test.strip()) and NPM_DEFAULT_TEST not in test
    if tested:
        # `bun test` is Bun's own test runner, not the script
        prop.add("unit", "bun run test" if pm == "bun" else f"{pm} test", "package.json")
        prop.guard("**/*.test.*", "**/*.spec.*", "**/__tests__/**",
                   *(f"{d}/**" for d in NODE_TEST_FOLDERS if (root / d).is_dir()),
                   *sorted(p.name for pattern in NODE_TEST_CONFIGS for p in root.glob(pattern)))
    lint = [f"{pm} run {name}" for name in ("lint", "typecheck") if isinstance(scripts.get(name), str)]
    if lint and "lint" not in prop.checks:
        prop.add("lint", " && ".join(lint), "package.json")
    elif isinstance(scripts.get("typecheck"), str):  # a Makefile or ruff has the lint check
        prop.add("typecheck", f"{pm} run typecheck", "package.json")
    if prop.checks != before or prop.make_runs_node or (prop.checks and not (root / "pyproject.toml").is_file()):
        prop.prepare = install
        if install:
            words = {w for name, cmd in prop.checks.items() if name not in before for w in cmd.split()}
            runs: dict[str, str] = {name: scripts[name] for name in ("test", "lint", "typecheck") if name in words}
            if "Makefile" in prop.found_in:
                runs["Makefile"] = _read(root / "Makefile")
            _next_env(root, package, runs, pm, install, prop)


def _next_env(root: Path, package: dict[str, Any], runs: dict[str, str], pm: str, install: str, prop: Proposal) -> None:
    """Next.js writes next-env.d.ts (the types of image imports) and its template ignores it: without it the type check
    of a clean worktree fails on every commit. runs: the scripts (and Makefile) the proposed checks run. Only a note: a
    copy needs a checkout where Next.js has run, and Next.js's own commands also rewrite tsconfig.json and, outside CI,
    install missing packages, so a commit broken there would pass."""
    text = "\n".join(runs.values())
    if (not any("next" in (package.get(kind) or {}) for kind in ("dependencies", "devDependencies"))
            or not ("typecheck" in runs or re.search(r"\btsc\b", text))
            or re.search(r"\bnext (?:typegen|build)\b", text) or _tracked(root, "next-env.d.ts")):
        return
    run = {"npm": "npx", "pnpm": "pnpm exec", "yarn": "yarn", "bun": "bunx"}[pm]
    prepare = f"{install} && CI=1 {run} next typegen && git checkout -q -- tsconfig.json"
    prop.notes.append("the type check needs next-env.d.ts, which git does not track. Unless the install writes it, "
                      f"set [verify] prepare = {json.dumps(prepare)} (next build before Next.js 15.5). It loads "
                      "next.config: set the variables that file requires, or list their env file in [verify] copy, "
                      "else no check runs")


def _tracked(root: Path, name: str) -> bool:
    return bool(subprocess.run(["git", "-C", str(root), "ls-files", "--", name], capture_output=True,
                               text=True).stdout.strip())


_NODE_TOOL = re.compile(r"\b(?:npm|npx|pnpm|yarn|bun|bunx)\b")


def _make(root: Path, prop: Proposal) -> None:
    """The Makefile's own targets come before what the other files suggest: a target can run the suite in parts, or a
    format check beside the linter. They are proposed as they are, never as the command inside: what a recipe runs also
    depends on prerequisites, other rules, variables and includes. The Makefile is guarded: it says what they do."""
    text = _read(root / "Makefile")
    for target, name in (("test", "unit"), ("lint", "lint")):
        if re.search(rf"(?m)^{target}[ \t]*::?(?![:=])", text):
            prop.add(name, f"make {target}", "Makefile")
            prop.guard("Makefile")
            prop.make_runs_node |= _NODE_TOOL.search(text) is not None
    if prop.checks.get("unit") == "make test" and re.search(r"\b(?:tox|nox)\b", text):
        prop.guard(*_python_guard(root))
    if prop.checks.get("unit") == "make test" and "pytest" in text:
        prop.guard(*_python_guard(root))
        prop.notes.append("make test writes no JUnit report: for the failing tests' names and the test count, make the "
                          "unit check a pytest command with --junitxml={junit} and junit = true")


def _go_rust(root: Path, prop: Proposal) -> None:
    if (root / "go.mod").is_file():
        prop.add("unit", "go test ./...", "go.mod")
        prop.add("lint", "go vet ./...", "go.mod")
        prop.guard("**/*_test.go")
    if (root / "Cargo.toml").is_file():
        prop.add("unit", "cargo test", "Cargo.toml")
        prop.guard("tests/**")


def base_branch(root: Path) -> str | None:
    """origin's default branch (origin/main), else a local main or master."""
    def git(*args: str) -> str:
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else ""

    if head := git("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"):
        return head
    for name in ("main", "master"):
        if git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
            return name
    return None


COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")  # docker compose's order
_KEY = re.compile(r"""^(?P<key>"[^"]+"|'[^']+'|[^\s:#][^:#]*?)\s*:(?:\s+(?P<value>.*?))?\s*$""")


@dataclass
class Compose:
    """The services of a repository's compose file that publish ports (work order 6, W5): what a re-run's tests are
    likely to need. Read with a small reader of the file's block structure, not a YAML parser (standard library only):
    a file it cannot read gives no services, and nothing is proposed."""
    file: str
    # The compose project of the repository's own checkout, which a re-run's worktree, in another folder, does not
    # share; None when it cannot be told without running compose (an interpolated name with no value found).
    project: str | None
    services: list[str]  # no profile: started by `docker compose up`
    profiled: list[str]  # under a profile: started only when asked for

    def probe(self, service: str) -> str:
        project = shlex.quote(self.project) if self.project else "<project>"
        return f"docker compose -p {project} ps --status running --services | grep -Fqx -- {shlex.quote(service)}"

    def line(self, prepare: str | None, services: Sequence[str]) -> str:
        return " && ".join([*([prepare] if prepare else []), *map(self.probe, services)])

    def comments(self, prepare: str | None) -> list[str]:
        """Commented lines for [verify]: not on by default, since a service the tests never use would make every
        re-run fail as an environment failure."""
        out = [f"# {self.file} publishes ports for these services. Checked at the end of prepare, a service",
               "# that is down makes a re-run an environment failure, not the piece's failure",
               "# (docs/code-verify.md). Keep the services the tests use and "
               + ("put one line in place of the prepare line above:" if prepare else "uncomment one line:")]
        if self.project is None:
            out.append("# Replace <project> with the name `docker compose ls` shows for this checkout.")
        if self.services:
            out.append("# prepare = " + json.dumps(self.line(prepare, self.services)))
        if self.profiled:
            out.append("# with the services under a profile too (only if the tests start them):")
            out.append("# prepare = " + json.dumps(self.line(prepare, self.services + self.profiled)))
        return out


def _normalized(name: str) -> str:
    """A project name as docker compose makes one: lower case, letters, digits, - and _ only."""
    return re.sub(r"[^a-z0-9_-]", "", name.lower()).lstrip("-_")


def _dotenv(root: Path) -> dict[str, str]:
    """The plain KEY=value lines of the .env next to the compose file, which compose reads for its own variables."""
    out = {}
    for line in _read(root / ".env").splitlines() if (root / ".env").is_file() else []:
        if m := re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$", line):
            out[m[1]] = m[2].strip("\"'")
    return out


_INTERPOLATED = re.compile(r"\$\{(?P<var>[A-Za-z_]\w*)(?:(?P<op>:?-)(?P<default>[^}]*))?\}|\$(?P<bare>[A-Za-z_]\w*)")


def _project_name(root: Path, name: str | None) -> str | None:
    """The compose project name of the checkout at root, by compose's order: COMPOSE_PROJECT_NAME (this shell, then
    .env), the file's top-level name (its ${VAR} and ${VAR:-default} filled from the shell and .env), then the
    folder's name. None when the name has a variable with no value and no default."""
    env = {**_dotenv(root), **os.environ}
    if env.get("COMPOSE_PROJECT_NAME"):
        return _normalized(env["COMPOSE_PROJECT_NAME"]) or None
    if name:
        unknown = False

        def fill(m: re.Match[str]) -> str:
            nonlocal unknown
            var = m["var"] or m["bare"]
            value = env.get(var)
            if value or (value is not None and m["op"] != ":-"):
                return value
            if m["op"]:
                return m["default"]
            unknown = True
            return ""

        filled = _INTERPOLATED.sub(fill, name)
        return None if unknown else (_normalized(filled) or None)
    return _normalized(root.resolve().name) or "default"


def compose_services(root: Path) -> Compose | None:
    """The services with ports of the first compose file at the repository root, None without one or without such
    services."""
    path = next((root / n for n in COMPOSE_FILES if (root / n).is_file()), None)
    if path is None:
        return None
    name = None
    found: dict[str, dict[str, bool]] = {}
    top = svc_indent = key_indent = None
    current = pending = None
    for raw in _read(path).splitlines():
        line = re.sub(r"(^|\s)#.*$", "", raw.rstrip())
        if not line.strip() or line.strip() == "---":
            continue
        indent = len(line) - len(line.lstrip(" "))
        text = line.strip()
        if indent == 0:
            m = _KEY.match(text)
            top = m["key"] if m else None
            if top == "name" and m and m["value"]:
                name = m["value"].strip("\"'")
            svc_indent = key_indent = current = pending = None
            continue
        if top != "services":
            continue
        if svc_indent is None:
            svc_indent = indent
        if indent == svc_indent:
            m = _KEY.match(text)
            current = m["key"].strip("\"'") if m else None
            if current is not None:
                found.setdefault(current, {"ports": False, "profiles": False})
            key_indent = pending = None
            continue
        if current is None or indent < svc_indent:
            continue
        if key_indent is None:
            key_indent = indent
        if text.startswith("-") and indent >= key_indent:  # an item of the key above, indented or not
            if pending is not None:
                found[current][pending] = True
            continue
        if indent == key_indent:
            m = _KEY.match(text)
            key = m["key"] if m else None
            pending = None
            if key in ("ports", "profiles"):
                value = (m["value"] or "").strip() if m else ""
                if value and value not in ("[]", "null", "~"):
                    found[current][key] = True
                elif not value:
                    pending = key
    services = [s for s, f in found.items() if f["ports"] and not f["profiles"]]
    profiled = [s for s, f in found.items() if f["ports"] and f["profiles"]]
    if not services and not profiled:
        return None
    return Compose(path.name, _project_name(root, name), services, profiled)


def propose(root: Path) -> Proposal:
    prop = Proposal()
    for find in (_make, _python, _node, _go_rust, _python_without_pyproject):
        find(root, prop)
    prop.base = base_branch(root)
    prop.services = compose_services(root)
    if prop.no_tests and "unit" not in prop.checks:
        prop.notes.append(prop.no_tests)
    return prop
