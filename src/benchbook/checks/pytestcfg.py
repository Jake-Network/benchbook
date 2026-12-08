"""What pytest reads at the root of a repository: the config file it chooses, found the way pytest 9 finds it, and the
test files it collects when it runs there without arguments. Standard library only: files are read, nothing is run.

init proposes and guards a pytest check from this (proposals.py), and check verify compares the config at the
merge-base and the commit (guard.py). pytest's own rules are followed where a file can decide them; what only running
code can decide (a conftest.py's collect_ignore or hooks, options on the command line) is left out."""
from __future__ import annotations

import configparser
import fnmatch
import glob
import os
import shlex
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# The files pytest looks for, in its order (_pytest.config.findpaths.CONFIG_LOADERS_BY_NAME). The dedicated ones are
# the source of the config even without a pytest table; the others only with theirs.
CONFIG_NAMES = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
DEDICATED = CONFIG_NAMES[:4]
DEFAULT_PYTHON_FILES = ("test_*.py", "*_test.py")
DEFAULT_NORECURSEDIRS = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}")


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


def _ini(text: str, section: str) -> dict[str, Any] | None:
    ini = configparser.ConfigParser(interpolation=None, strict=False, default_section="\0")
    ini.optionxform = str  # type: ignore[assignment,method-assign]  # pytest's names are case-sensitive
    ini.read_string(text)
    return dict(ini[section]) if ini.has_section(section) else None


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


def find(read: Callable[[str], str | None]) -> Config:
    """The config pytest reads at the root: read(name) gives a root file's text, None when there is none; it raises
    OSError or UnicodeDecodeError for a file pytest cannot read, which stops pytest there."""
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
        except (tomllib.TOMLDecodeError, configparser.Error, ValueError, OSError):  # UnicodeDecodeError included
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


def collected(root: Path, files: Iterable[str], cfg: Config) -> list[str]:
    """The .py files among files (repository paths, '/'-separated) that pytest collects at root without arguments: a
    file named in testpaths whatever its name; under a folder of testpaths (or root), a file whose name or path
    matches python_files (fnmatch_ex), in no folder below it that is __pycache__, a virtual environment (pyvenv.cfg,
    conda-meta/history) or matches norecursedirs. What a conftest.py adds (collect_ignore, hooks) is not seen."""
    root = root.absolute()
    patterns = cfg.args("python_files")
    patterns = list(DEFAULT_PYTHON_FILES) if patterns is None else patterns
    norecurse = cfg.args("norecursedirs")
    norecurse = list(DEFAULT_NORECURSEDIRS) if norecurse is None else norecurse
    starts = initial_paths(root, cfg)
    ignored: dict[str, bool] = {}

    def ignore(folder: str) -> bool:
        if folder not in ignored:
            p = root / folder
            ignored[folder] = (p.name == "__pycache__" or (p / "pyvenv.cfg").is_file()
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
                    and any(_fnmatch_ex(pat, root / f) for pat in patterns)):
                out.append(f)
                break
    return out
