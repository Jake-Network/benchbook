"""What pytest reads at the root of a repository: the config file it chooses, found the way pytest 9 finds it, and the
test files it collects when it runs there without arguments. Standard library only: files are read, nothing is run.

init proposes and guards a pytest check from this (proposals.py). pytest's own rules are followed where a file can
decide them; what only running code can decide (a conftest.py's collect_ignore or hooks, options on the command line)
is left out. check verify does not emulate which config pytest picks (guard.pytest_config_changed): it compares the
pytest part (pytest_part) of every file that could be a config, and the files a check names (files_named)."""
from __future__ import annotations

import fnmatch
import glob
import os
import re
import shlex
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# The files pytest looks for, in its order (_pytest.config.findpaths.CONFIG_LOADERS_BY_NAME). The dedicated ones are
# the source of the config even without a pytest table; the others only with theirs.
CONFIG_NAMES = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
DEDICATED = CONFIG_NAMES[:4]
DEFAULT_PYTHON_FILES = ("test_*.py", "*_test.py")
DEFAULT_NORECURSEDIRS = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}")
# pytest reads a file of any other name passed with -c by its suffix (_pytest.config.findpaths.CONFIG_LOADERS_BY_SUFFIX)
SUFFIXES = (".toml", ".ini", ".cfg")
BOM = "\ufeff"  # iniconfig, pytest's ini reader, drops it

# pytest's own options of the "args" and "paths" types it reads on a run or while it collects tests, which it splits
# with shlex.split in an ini file and needs as a list of strings in a TOML table it reads natively; its "linelist"
# ones need a list there too (Config._getini_ini, _getini_toml). doctest_optionflags is left out: it is read only when
# doctests are collected.
SPLIT_OPTIONS = ("addopts", "norecursedirs", "python_classes", "python_files", "python_functions", "pythonpath",
                 "required_plugins", "testpaths", "usefixtures")
LIST_OPTIONS = (*SPLIT_OPTIONS, "filterwarnings", "markers")
# A word names pytest by its last path component: pytest, .venv/bin/pytest, py.test, the module of python -m pytest
PYTEST_PROGRAMS = ("pytest", "py.test")
# Runners that can hand their arguments on to a pytest they run without naming it (tox -e py -- @sel.txt, nox -s tests
# -- -c ci.ini, hatch run test @args.txt, make test ARGS=@args.txt, just, poetry run, pdm run, uv run, pipenv, rye)
PYTEST_RUNNERS = ("tox", "nox", "hatch", "make", "gmake", "just", "poetry", "pdm", "uv", "pipenv", "rye")
_OPERATOR_CHARS = frozenset("();<>|&")


@dataclass(frozen=True)
class Config:
    name: str | None = None  # the file pytest reads; None: none at the root
    options: dict[str, Any] = field(default_factory=dict)  # as written: str in an ini file, TOML values in a .toml
    unreadable: bool = False  # pytest stops on it (a parse error, a table it refuses)

    def args(self, key: str) -> list[str] | None:
        """An option of pytest's "args" type (python_files, testpaths, norecursedirs): None when the config does not
        set it, so pytest's default applies, and [] when it sets it empty. A string is split as pytest splits it."""
        value = self.options.get(key)
        if isinstance(value, list):
            return [str(v) for v in value]
        if not isinstance(value, str):
            return None
        try:
            return shlex.split(value)
        except ValueError:  # an unclosed quote: pytest stops on it too
            return value.split()


def _ini_sections(text: str) -> dict[str, dict[str, str]]:
    """The sections of an ini file as iniconfig, pytest's reader, parses it (iniconfig._parse.parse_ini_data as
    IniConfig(path) calls it, inline comments kept; names are case-sensitive). ValueError where it refuses the file: a
    value before any section, a line with neither '=' nor ':', an empty section name, a continuation with no value to
    continue, a section or a name given twice."""
    sections: dict[str, dict[str, str]] = {}
    section: str | None = None
    name: str | None = None
    for no, line in enumerate(text.removeprefix(BOM).splitlines(True), 1):
        line = "" if line.lstrip()[:1] in "#;" else line.rstrip()  # a blank line included
        if not line:
            continue
        if line[0] == "[":
            head = line
            for c in "#;":
                head = head.split(c)[0].rstrip()
            if head[-1] == "]":
                if not head[1:-1]:
                    raise ValueError(f"line {no}: empty section name")
                section, name = head[1:-1], None
                if section in sections:
                    raise ValueError(f"line {no}: duplicate section {section!r}")
                sections[section] = {}
                continue
            line = " " + line.strip()  # iniconfig reads it as a continuation
        if not line[0].isspace():
            key, eq, value = line.partition("=")
            if not eq or ":" in key:
                key, colon, value = line.partition(":")
                if not colon:
                    raise ValueError(f"line {no}: unexpected line")
            if section is None:
                raise ValueError(f"line {no}: no section header defined")
            name = key.strip()
            if name in sections[section]:
                raise ValueError(f"line {no}: duplicate name {name!r}")
            sections[section][name] = value.strip()
        elif section is None or name is None:
            raise ValueError(f"line {no}: unexpected value continuation")
        else:
            old = sections[section][name]
            sections[section][name] = f"{old}\n{line.strip()}" if old else line.strip()
    return sections


def _ini(text: str, section: str) -> dict[str, Any] | None:
    sections = _ini_sections(text)
    return dict(sections[section]) if section in sections else None


def pytest_part(name: str, text: str) -> Any:
    """What pytest can take from a file of this name, wherever it is and whichever pytest reads it: the [pytest] and
    [tool.pytest] tables of a .toml, the [pytest] and [tool:pytest] sections of a .ini or .cfg (which of them counts
    depends on the file's name and pytest's version, so both); None for another suffix. Raises ValueError
    (UnicodeDecodeError, a TOML error, an ini file iniconfig refuses) when the file does not parse."""
    suffix = Path(name).suffix
    if suffix == ".toml":
        data = tomllib.loads(text)
        tool = data.get("tool")
        return tool.get("pytest") if isinstance(tool, dict) else None, data.get("pytest")
    if suffix in (".ini", ".cfg"):
        return _ini(text, "pytest"), _ini(text, "tool:pytest")
    return None


def _shell_text(script: str) -> str:
    """script as shlex can split it the way the shell does: the comments the shell drops left out (from a '#' that
    starts a word, after a blank or an operator, outside quotes, to the end of its line; a '#' inside a word is part of
    it, @selection#1.txt, where shlex's own rule would end the word there), a backslash before a line break dropped
    with it, and a line break outside quotes made the ';' it is to the shell."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(script):
        c = script[i]
        if c == "\\" and quote != "'":
            if script[i + 1:i + 2] != "\n":
                out.append(script[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "#" and (not out or len(out[-1]) == 1 and (out[-1].isspace() or out[-1] in _OPERATOR_CHARS)):
            while i < len(script) and script[i] != "\n":
                i += 1
            continue
        elif c == "\n":
            c = ";"
        out.append(c)
        i += 1
    return "".join(out)


def _shell_words(script: str) -> list[str]:
    """The words of a shell script as the shell splits them, its operators and redirections included
    (`@args.txt; status=$?`, `-c x.ini>log`), its comments left out (_shell_text)."""
    lexer = shlex.shlex(_shell_text(script), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # an unclosed quote
        return re.split(r"[\s;&|<>()]+", script)


def named_in(args: Sequence[str]) -> tuple[list[str], list[str]]:
    """(the configs, the arguments files) pytest arguments name: -c, --config-file and @, as written (relative to where
    pytest runs), a path outside the repository left out. pytest (8.2) reads an @file with argparse's
    fromfile_prefix_chars: one argument per line, as written, an @ in it naming a further file."""
    configs: list[str] = []
    files: list[str] = []
    for i, w in enumerate(args):
        if w in ("-c", "--config-file"):
            configs.append(args[i + 1] if i + 1 < len(args) else "")
        elif w.startswith("--config-file="):
            configs.append(w.partition("=")[2])
        elif w.startswith("-c") and not w.startswith("--"):
            configs.append(w[3:] if w.startswith("-c=") else w[2:])  # argparse takes one '=' off
        elif w.startswith("@"):
            files.append(w[1:])

    def paths(names: list[str]) -> list[str]:
        return list(dict.fromkeys(n for p in names if (n := p.removeprefix("./").strip("/")) and not os.path.isabs(p)))

    return paths(configs), paths(files)


def _commands(script: str) -> list[list[str]]:
    """The simple commands of a shell script, each as its words: split at the shell's operators (; & && || | ( ) and
    line breaks), the target of a redirection (>log, 2>&1) left out. One command of every word when the script has
    an unclosed quote, which the shell refuses."""
    commands: list[list[str]] = [[]]
    target = False
    for w in _shell_words(script):
        if w and set(w) <= _OPERATOR_CHARS:
            if "<" in w or ">" in w:
                target = True
            else:
                commands.append([])
            continue
        if not target:
            commands[-1].append(w)
        target = False
    return [c for c in commands if c]


def _names_pytest(word: str) -> bool:
    name = word.rsplit("/", 1)[-1]
    return name in PYTEST_PROGRAMS or name in PYTEST_RUNNERS or word == "-mpytest"


def pytest_arguments(script: str, depth: int = 0) -> list[str]:
    """The words a shell script may pass to pytest: in each simple command, the words after the first that names
    pytest (PYTEST_PROGRAMS by its last path component, so pytest, .venv/bin/pytest, py.test, python -m pytest, and
    pytest behind a wrapper that names it: timeout 600 pytest, coverage run -m pytest) or a runner that can hand its
    arguments on to a pytest it runs without naming it (PYTEST_RUNNERS: tox -e py -- @sel.txt, hatch run test
    @args.txt, uv run, poetry run), a variable's value among them split into words (make test ARGS='-c ci.ini');
    the value of a PYTEST_ADDOPTS it sets, split as pytest splits it, whatever command it is set for; and the same of
    a script quoted in it (sh -c '...', bash -lc "..."), a few levels deep. Another program's options stay out
    (nginx -t -c conf/nginx.conf). Guarding errs toward too much: a word that names pytest or a runner as another
    program's argument (pip install pytest -c constraints.txt) counts too, since a file compared for nothing costs a
    review and a file missed lets a weakening through. A script file or an unknown runner that runs pytest hands it
    nothing seen here; pytest's own config files are compared whatever the command (guard.pytest_config_changed)."""
    out: list[str] = []
    for words in _commands(script):
        for w in words:
            var, eq, value = w.partition("=")
            if eq and re.fullmatch(r"[A-Za-z_]\w*", var):
                if var == "PYTEST_ADDOPTS":
                    try:
                        out += shlex.split(value)
                    except ValueError:  # pytest stops on it
                        out += value.split()
                    continue
                w = value
            if depth < 3 and any(c.isspace() for c in w):
                out += pytest_arguments(w, depth + 1)
        at = next((i for i, w in enumerate(words) if _names_pytest(w)), None)
        for w in words[at + 1:] if at is not None else ():
            var, eq, value = w.partition("=")
            if eq and re.fullmatch(r"[A-Za-z_]\w*", var):  # make test ARGS='-c ci.ini', pytest -o addopts=@x
                try:
                    out += shlex.split(value)
                except ValueError:
                    out += value.split()
            else:
                out.append(w)
    return out


def handed(cmd: str) -> tuple[list[str], list[str]]:
    """(the configs, the arguments files) a check command hands pytest to read (named_in of pytest_arguments): a
    config with -c or --config-file, an arguments file with @ (pytest 8.2), as written (relative to where the command
    runs). The files an arguments file names in turn are read by the guard (guard.files_handed)."""
    return named_in(pytest_arguments(cmd))


def files_named(cmd: str) -> list[str]:
    """Every file handed names, configs first."""
    configs, files = handed(cmd)
    return list(dict.fromkeys([*configs, *files]))


def addopts_in(name: str, text: str) -> list[str]:
    """The addopts of every pytest table or section of a file (pytest_part), split as pytest splits a string; [] when
    the file does not parse."""
    try:
        part = pytest_part(name, text)
    except ValueError:
        return []
    out: list[str] = []
    for table in part or ():
        for t in (table, table.get("ini_options")) if isinstance(table, dict) else ():
            value = t.get("addopts") if isinstance(t, dict) else None
            if isinstance(value, list):
                out += [str(v) for v in value]
            elif isinstance(value, str):
                try:
                    out += shlex.split(value)
                except ValueError:
                    out += value.split()
    return out


def _pyproject(data: dict[str, Any]) -> dict[str, Any] | None:
    """[tool.pytest] (TOML values) or [tool.pytest.ini_options] (strings), None without either. ValueError where
    pytest stops: both at once, or an ini_options that is not a table."""
    tool = data.get("tool")
    table = tool.get("pytest") if isinstance(tool, dict) else None
    if not isinstance(table, dict):
        return None
    native = {k: v for k, v in table.items() if k != "ini_options"}
    ini = table.get("ini_options")
    if native and ini is not None or ini is not None and not isinstance(ini, dict):
        raise ValueError("pytest refuses this table")
    if native:
        return native
    if isinstance(ini, dict):
        return {k: v if isinstance(v, list) else str(v) for k, v in ini.items()}
    return None


def _native(name: str, data: dict[str, Any]) -> bool:
    """Whether pytest reads the options of a parsed .toml file as TOML values: a [pytest] table, or a [tool.pytest]
    table without ini_options (whose values it reads as ini strings)."""
    if name != "pyproject.toml":
        return True
    tool = data.get("tool")
    table = tool.get("pytest") if isinstance(tool, dict) else None
    return isinstance(table, dict) and "ini_options" not in table


def _refused(options: dict[str, Any], native: bool) -> bool:
    """Whether pytest stops on one of its own options (SPLIT_OPTIONS, LIST_OPTIONS): in a table it reads natively, a
    value that is not a list of strings; elsewhere, a string with an unclosed quote."""
    for key in LIST_OPTIONS if native else SPLIT_OPTIONS:
        value = options.get(key)
        if value is None:
            continue
        if native:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                return True
        elif isinstance(value, str):
            try:
                shlex.split(value)
            except ValueError:
                return True
    return False


def find(read: Callable[[str], str | None]) -> Config:
    """The config pytest reads at the root: read(name) gives a root file's text, None when there is none; it raises
    OSError or UnicodeDecodeError for a file pytest cannot read, which stops pytest there. unreadable also where pytest
    refuses the file (iniconfig's rules for an ini file, _ini_sections) or one of its options (_refused)."""
    for name in CONFIG_NAMES:
        try:
            text = read(name)
            if text is None:
                continue
            if name.endswith(".toml"):
                data = tomllib.loads(text)
                if name == "pyproject.toml":
                    options = _pyproject(data)
                elif "pytest" in data:
                    if not isinstance(data["pytest"], dict):
                        raise ValueError("not a table")
                    options = dict(data["pytest"])
                elif any(not isinstance(v, dict) for v in data.values()):
                    raise ValueError("options outside the [pytest] table")
                else:
                    options = {}
            elif name == "setup.cfg":
                options = _ini(text, "tool:pytest")
                if options is None and _ini(text, "pytest") is not None:
                    raise ValueError("pytest refuses [pytest] in setup.cfg")
            else:
                options = _ini(text, "pytest")
                if options is None and name in DEDICATED:
                    options = {}
            if options is not None and _refused(options, native=name.endswith(".toml") and _native(name, data)):
                raise ValueError("pytest refuses an option")
        except (tomllib.TOMLDecodeError, ValueError, OSError):  # UnicodeDecodeError included
            return Config(name, unreadable=True)
        if options is not None:
            return Config(name, options)
    return Config()


def find_on_disk(root: Path) -> Config:
    def read(name: str) -> str | None:
        return (root / name).read_text(encoding="utf-8") if (root / name).is_file() else None

    return find(read)


def _fnmatch_ex(pattern: str, path: Path) -> bool:
    """pytest's _pytest.pathlib.fnmatch_ex: a pattern without a '/' against the file name, one with a '/' against the
    whole absolute path, after a leading '*/' (fnmatch's '*' crosses '/')."""
    if "/" not in pattern:
        return fnmatch.fnmatch(path.name, pattern)
    return fnmatch.fnmatch(str(path), pattern if os.path.isabs(pattern) else f"*/{pattern}")


def initial_paths(root: Path, cfg: Config) -> list[str]:
    """What pytest collects from when it runs at root without arguments ('.' for root itself), as
    Config._decide_args does: each testpaths entry globbed (recursive, from root), else root."""
    return testpaths_found(root, cfg) or ["."]


def testpaths_found(root: Path, cfg: Config) -> list[str]:
    """The paths in the repository the testpaths entries glob to, '/'-separated from root; [] when none does."""
    found = []
    for t in cfg.args("testpaths") or []:
        for p in sorted(glob.glob(t, root_dir=root, recursive=True)):
            rel = os.path.relpath(root / p, root).replace(os.sep, "/")
            if rel != ".." and not rel.startswith("../"):
                found.append(rel)
    return list(dict.fromkeys(found))


def ignore_options(cfg: Config) -> tuple[list[str], list[str]]:
    """(the --ignore paths, the --ignore-glob patterns) of the config's addopts, as written."""
    paths: list[str] = []
    globs: list[str] = []
    args = cfg.args("addopts") or []
    for i, a in enumerate(args):
        for opt, into in (("--ignore", paths), ("--ignore-glob", globs)):
            if a == opt and i + 1 < len(args):
                into.append(args[i + 1])
            elif a.startswith(opt + "="):
                into.append(a[len(opt) + 1:])
    return paths, globs


def collected(root: Path, files: Iterable[str], cfg: Config) -> list[str]:
    """The .py files among files (repository paths, '/'-separated) that pytest collects at root without arguments: a
    file named in testpaths whatever its name; under a folder of testpaths (or root), a file whose name or path
    matches python_files (fnmatch_ex), in no folder below it that is __pycache__, a virtual environment (pyvenv.cfg,
    conda-meta/history) or matches norecursedirs, and neither it nor such a folder left out by the --ignore (the
    path) or --ignore-glob (fnmatch on the absolute path) options in addopts, which pytest does not apply to a
    testpaths entry itself (main.pytest_ignore_collect). [] when pytest cannot read the config. What a
    conftest.py adds (collect_ignore, hooks) is not seen."""
    if cfg.unreadable:
        return []
    root = root.absolute()
    ignore_paths, ignore_globs = ignore_options(cfg)
    ignore_set = {os.path.abspath(root / p) for p in ignore_paths}
    ignore_pats = [os.path.abspath(root / g) for g in ignore_globs]

    def left_out(p: Path) -> bool:
        return str(p) in ignore_set or any(fnmatch.fnmatch(str(p), g) for g in ignore_pats)

    patterns = cfg.args("python_files")
    patterns = list(DEFAULT_PYTHON_FILES) if patterns is None else patterns
    norecurse = cfg.args("norecursedirs")
    norecurse = list(DEFAULT_NORECURSEDIRS) if norecurse is None else norecurse
    starts = initial_paths(root, cfg)
    ignored: dict[str, bool] = {}

    def ignore(folder: str) -> bool:
        if folder not in ignored:
            p = root / folder
            ignored[folder] = (p.name == "__pycache__" or left_out(p) or (p / "pyvenv.cfg").is_file()
                               or (p / "conda-meta" / "history").is_file()
                               or any(_fnmatch_ex(pat, p) for pat in norecurse))
        return ignored[folder]

    out = []
    for f in files:
        if not f.endswith(".py"):
            continue
        for start in starts:
            if f == start:
                out.append(f)
                break
            if start != "." and not f.startswith(start + "/"):
                continue
            below = f.split("/")[:-1][0 if start == "." else start.count("/") + 1:]
            base = "" if start == "." else start + "/"
            if (not any(ignore(base + "/".join(below[:i + 1])) for i in range(len(below)))
                    and any(_fnmatch_ex(pat, root / f) for pat in patterns) and not left_out(root / f)):
                out.append(f)
                break
    return out
