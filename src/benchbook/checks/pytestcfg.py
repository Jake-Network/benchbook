"""What pytest reads at the root of a repository: the config file it chooses, found the way pytest 9 finds it, and the
test files it collects when it runs there without arguments. Standard library only: files are read, nothing is run.

init proposes and guards a pytest check from this (proposals.py), and check verify compares the config at the
merge-base and the commit (guard.py). pytest's own rules are followed where a file can decide them; what only running
code can decide (a conftest.py's collect_ignore or hooks, options on the command line) is left out."""
from __future__ import annotations

import configparser
import shlex
import tomllib
from collections.abc import Callable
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
    """The config pytest reads at the root: read(name) gives a root file's text, None when there is none."""
    for name in CONFIG_NAMES:
        text = read(name)
        if text is None:
            continue
        try:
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
        except (tomllib.TOMLDecodeError, configparser.Error, ValueError):
            return Config(name, unreadable=True)
        if options is not None:
            return Config(name, options)
    return Config()


def find_on_disk(root: Path) -> Config:
    def read(name: str) -> str | None:
        try:
            return (root / name).read_text(encoding="utf-8") if (root / name).is_file() else None
        except (OSError, UnicodeDecodeError):
            return ""  # there, but not text pytest can read: it stops on it

    return find(read)
