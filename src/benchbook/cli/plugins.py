"""The benchbook plugins Claude Code has installed, as its installed_plugins.json lists them: one entry per scope, and
for the local and project scopes one per folder it was installed from (projectPath). uninstall removes what was
installed from the checkout it runs in; doctor checks what Claude Code loads there."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

PLUGIN = "benchbook@benchbook"
PLUGINS = (PLUGIN, "benchbook-mcp@benchbook")
# The plugin's id before the rename. An install from then runs `assay mcp` and `assay hook`, which keep working
# during 0.1.x, so it passes doctor; the detail says how to switch.
LEGACY_PLUGIN = "assay@assay"


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


@dataclass(frozen=True)
class Installed:
    plugin: str
    scope: str | None  # user, local, project or managed; None in entries from before scopes
    project: Path | None  # the folder a local or project install was made from: a checkout or a folder in it
    path: Path | None  # the installed copy of the plugin's files

    def applies_to(self, root: Path | None) -> bool:
        """Whether this install belongs to the checkout at root: every install except one made from another checkout."""
        if self.scope not in ("local", "project") or self.project is None:
            return True
        if root is None:
            return False
        here, project = root.resolve(), self.project.resolve()
        # A deleted folder is no part of the checkout around it: an agent's worktree lives inside the main one.
        # os.path answers False for a folder this user cannot read, where Path raises before Python 3.14.
        return project == here or os.path.isdir(project) and here == next(
            (d for d in (project, *project.parents) if os.path.exists(d / ".git")), None)

    @property
    def gone(self) -> bool:
        """Whether the folder the install was made from is no longer there. One this user cannot read is there."""
        try:
            if self.project is not None:
                self.project.stat()
        except (FileNotFoundError, NotADirectoryError):
            return True
        except OSError:
            pass
        return False

    def command(self, verb: str) -> list[str]:
        """`claude plugin <verb>` for this install. Without --scope, uninstall means the user scope and update the
        narrowest one; a local or project install is also found only from the folder it was made from."""
        scope = ["--scope", self.scope] if self.scope in ("user", "local", "project", "managed") else []
        return ["claude", "plugin", verb, self.plugin, *scope]

    def line(self, verb: str) -> str:
        """The command to paste, from any folder. For a gone one it makes the folder again, to be deleted afterwards."""
        command = shlex.join(self.command(verb))
        if self.scope not in ("local", "project") or self.project is None:
            return command
        folder = shlex.quote(str(self.project))
        if not self.gone:
            return f"cd {folder} && {command}"
        # Claude Code edits the settings of the git checkout around the folder: without a repository of its own, the
        # recreated folder of a worktree in .claude/worktrees turns the plugin off in the main checkout (2.1.335).
        return f"mkdir -p {folder} && cd {folder} && git init -q && {command}"


def main_worktree(folder: Path) -> Path | None:
    try:
        p = subprocess.run(["git", "-C", str(folder), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    common = Path(p.stdout.strip())
    return common.parent if p.returncode == 0 and common.name == ".git" else None


def list_file() -> Path:
    return claude_dir() / "plugins" / "installed_plugins.json"


def installed() -> list[Installed] | None:
    """Every install of a benchbook plugin, under its current id or the pre-rename one. None when the list is there and
    cannot be read: that is not the same as nothing installed."""
    try:
        data = json.loads(list_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    plugins = data.get("plugins", data) if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return None
    out = []
    for plugin in (*PLUGINS, LEGACY_PLUGIN):
        if plugin not in plugins:
            continue
        entries = plugins[plugin]
        for e in entries if isinstance(entries, list) else [entries]:
            e = e if isinstance(e, dict) else {}
            scope, project, files = e.get("scope"), e.get("projectPath"), e.get("installPath")
            out.append(Installed(plugin, scope if isinstance(scope, str) else None,
                                 Path(project) if isinstance(project, str) else None,
                                 Path(files) if isinstance(files, str) else None))
    return out
