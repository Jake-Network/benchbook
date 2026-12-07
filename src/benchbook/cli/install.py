"""`benchbook install` and `benchbook uninstall` (T07): one line in, one line out.

install, for Claude Code (the default): the CLI at this version (`uv tool install benchbook==<version>` for a release,
the git repository for a development build, which is not on PyPI), the
marketplace and the hook plugin (`benchbook@benchbook`; the MCP server is the separate `benchbook-mcp` plugin,
installed only with --mcp). Without a `claude` command the Claude Code steps are printed instead of run. For Codex,
Cursor and Gemini CLI, it merges the packaged hooks into the user's settings.

uninstall removes the plugins (or prints how), the state directory's spool and logs, this checkout's .benchbook/ when
git answers that it tracks nothing there (a failing git, a broken index or a directory outside git keeps it) and its
.git/info/exclude line, and benchbook's entries in installed hook manifests. The embedded database is removed only
with --purge, and only when its directory holds a PostgreSQL cluster whose server is confirmed stopped.
Every step is listed as it is done; --dry-run lists them only."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import config
from ..errors import BenchbookError
from .plugins import LEGACY_PLUGIN, PLUGINS, installed, list_file, main_worktree

MARKETPLACE = "Jake-Network/benchbook"
HARNESSES = ("claude-code", "codex", "cursor", "gemini")


@dataclass
class Plan:
    """What install or uninstall does: commands to run and files to change, in order, and what happened."""
    dry_run: bool = False
    done: list[str] = field(default_factory=list)

    def run(self, argv: list[str], *, optional: bool = False, cwd: Path | None = None) -> bool:
        """Run argv (or, dry or without the program, print it). optional: a failure is reported, not raised."""
        shown = shlex.join(argv)  # pasted into a shell: a path with a space stays one argument
        if cwd is not None:
            shown = f"cd {shlex.quote(str(cwd))} && {shown}"
        if self.dry_run:
            self.done.append(f"would run: {shown}")
            return True
        if shutil.which(argv[0]) is None:
            self.done.append(f"run yourself ({argv[0]} not found): {shown}")
            return False
        p = subprocess.run(argv, capture_output=True, text=True, cwd=cwd)
        if p.returncode != 0:
            msg = f"failed (exit {p.returncode}): {shown}: {(p.stderr or p.stdout).strip()[-300:]}"
            if not optional:
                raise BenchbookError(msg)
            self.done.append(msg)
            return False
        self.done.append(f"ran: {shown}")
        return True

    def remove(self, path: Path, what: str) -> None:
        if not path.exists() and not path.is_symlink():
            return
        if self.dry_run:
            self.done.append(f"would remove {what}: {path}")
            return
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        self.done.append(f"removed {what}: {path}")


def version() -> str:
    from .. import __version__

    return str(__version__)


GIT_SOURCE = "git+https://github.com/Jake-Network/benchbook"
RELEASE = re.compile(r"\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?")
_UNREAD = object()


def install_source() -> dict[str, Any] | None:
    """Where this benchbook was installed from (PEP 610 direct_url.json); None for an index install or when unknown."""
    from importlib.metadata import PackageNotFoundError, distribution

    try:
        raw = distribution("benchbook").read_text("direct_url.json")
    except PackageNotFoundError:
        return None
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def running_python() -> str:
    """The interpreter a reinstall asks uv for: the base interpreter of this environment by path, the one whose ABI is
    known to work. A version alone (3.14) lets uv choose a free-threaded 3.14t found earlier on PATH. The tool's own
    venv interpreter is not it: the reinstall replaces that venv. When the path is gone, the version with its variant
    named, 3.14+gil or 3.14t, since 3.14 alone accepts either."""
    import sysconfig

    base = getattr(sys, "_base_executable", None) or sys.executable
    if base and os.path.isfile(base):
        return str(base)
    variant = "t" if sysconfig.get_config_var("Py_GIL_DISABLED") else "+gil"
    return f"{sys.version_info.major}.{sys.version_info.minor}{variant}"


def cli_install_command(v: str | None = None, source: Any = _UNREAD) -> list[str] | None:
    """The command that installs this build's CLI again, or None when no source reproduces it.

    A release is on PyPI under its version. A development build (`0.1.devN+g<commit>`) never is: it is reinstalled
    from the git repository and commit it was installed from, and from the same subdirectory when the package was not
    at the repository's root. A build from a local directory, a modified checkout or a source this function cannot
    write back as a uv requirement has nothing to pin, and its CLI is left as it is.

    Every command names the interpreter running now (--python, running_python()), so the tool keeps its ABI: uv may
    otherwise pick a free-threaded build, for which the embedded server's wheel does not exist."""
    v = version() if v is None else v
    uv = ["uv", "tool", "install", "--python", running_python()]
    if RELEASE.fullmatch(v):
        return [*uv, f"benchbook=={v}"]
    src = install_source() if source is _UNREAD else source
    vcs = (src or {}).get("vcs_info") or {}
    url, commit, subdir = (src or {}).get("url"), vcs.get("commit_id"), (src or {}).get("subdirectory")
    if not (vcs.get("vcs") == "git" and isinstance(url, str) and url and "#" not in url
            and isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{7,64}", commit)):
        return None
    if subdir is None:
        return [*uv, "--from", f"git+{url}@{commit}", "benchbook"]
    if isinstance(subdir, str) and re.fullmatch(r"[\w.\-/]+", subdir) and ".." not in subdir.split("/"):
        return [*uv, "--from", f"git+{url}@{commit}#subdirectory={subdir}", "benchbook"]
    return None


def _path_note(plan: Plan) -> None:
    """uv warns when its tool folder is not on PATH, but Plan.run keeps uv's output to itself: say so here, or the next
    shell finds no benchbook (uvx benchbook install, in a container's non-root user)."""
    p = subprocess.run(["uv", "tool", "dir", "--bin"], capture_output=True, text=True)
    bin_dir = p.stdout.strip()
    def same(d: str) -> str:  # case (Windows), symlinks and ~ do not make another folder
        return os.path.normcase(os.path.realpath(os.path.expanduser(d)))

    on_path = {same(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d}
    if p.returncode == 0 and bin_dir and same(bin_dir) not in on_path:
        plan.done.append(f"note: benchbook is in {bin_dir}, which is not on PATH: run uv tool update-shell, then open "
                         "a new shell")


def manifest(harness: str) -> dict[str, Any]:
    """The packaged hooks.json of a harness (the wheel's copy, else the repository's)."""
    here = Path(__file__).resolve().parents[1]  # the benchbook package
    for p in (here / "manifests" / harness / "hooks.json", here.parents[1] / "integrations" / harness / "hooks.json"):
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))  # type: ignore[no-any-return]
    raise BenchbookError(f"no hooks.json for {harness} in this install")


def manifest_target(harness: str) -> Path:
    if harness == "codex":
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json"
    if harness == "gemini":
        return Path(os.environ.get("GEMINI_CLI_HOME") or Path.home()) / ".gemini" / "settings.json"
    return Path.home() / ".cursor" / "hooks.json"


def _ours(entry: Any) -> bool:
    return isinstance(entry, dict) and "benchbook hook" in str(entry.get("command", ""))


def merge_manifest(current: dict[str, Any], ours: dict[str, Any]) -> dict[str, Any]:
    """current with benchbook's entries replaced by ours; everyone else's hooks stay as they are."""
    out = {**current, **{k: v for k, v in ours.items() if k not in ("hooks", "description")}}
    hooks = strip_manifest(current)["hooks"]
    for event, entries in (ours.get("hooks") or {}).items():
        hooks.setdefault(event, []).extend(entries)
    out["hooks"] = hooks
    return out


def strip_manifest(current: dict[str, Any]) -> dict[str, Any]:
    hooks = {}
    for event, entries in (current.get("hooks") or {}).items():
        if not isinstance(entries, list):
            hooks[event] = entries
            continue
        keep = []
        for entry in entries:
            handlers = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(handlers, list):
                other = [handler for handler in handlers if not _ours(handler)]
                if other or not handlers:
                    keep.append({**entry, "hooks": other})
            elif not _ours(entry):
                keep.append(entry)
        if keep or not entries:
            hooks[event] = keep
    return {**current, "hooks": hooks}


def _write_json(plan: Plan, path: Path, data: dict[str, Any], what: str) -> None:
    if plan.dry_run:
        plan.done.append(f"would write {what}: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    plan.done.append(f"wrote {what}: {path}")


def install(harness: str = "claude-code", *, dry_run: bool = False, mcp: bool = False,
            cli: bool = True) -> Plan:
    if harness not in HARNESSES:
        raise BenchbookError(f"--harness: one of {', '.join(HARNESSES)}")
    plan = Plan(dry_run)
    if cli:
        if (cmd := cli_install_command()) is not None:
            if plan.run(cmd, optional=True) and not dry_run:
                _path_note(plan)
        else:
            plan.done.append(f"kept the current benchbook CLI: build {version()} has no source to install it from "
                             f"again (a local or modified checkout); install one with uv tool install --python 3.13 "
                             f"--from {GIT_SOURCE} benchbook, or pass --no-cli")
    if harness == "claude-code":
        plugins = [PLUGINS[0], *([PLUGINS[1]] if mcp else [])]
        commands = " && ".join([f"claude plugin marketplace add {MARKETPLACE}",
                                *(f"claude plugin install {n}" for n in plugins)])
        if dry_run or shutil.which("claude") is not None:
            try:
                if plan.run(["claude", "plugin", "marketplace", "add", MARKETPLACE]):
                    for name in plugins:
                        plan.run(["claude", "plugin", "install", name])
            except BenchbookError as e:  # offline, or not logged in: the rest of the commands, not only the failure
                raise BenchbookError(f"{e}\nonce that works, run yourself: {commands}") from e
        else:  # one line with every command, not the first one alone and then all of them
            plan.done.append(f"run yourself (claude not found): {commands}")
    else:
        target = manifest_target(harness)
        current = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
        _write_json(plan, target, merge_manifest(current, manifest(harness)), f"{harness} hooks")
    plan.done.append("next: cd <your repository> && benchbook init")
    return plan


def uninstall(root: Path | None, *, dry_run: bool = False, purge: bool = False) -> Plan:
    plan = Plan(dry_run)
    _uninstall_plugins(plan, root)
    for harness in HARNESSES[1:]:
        target = manifest_target(harness)
        if target.is_file():
            try:
                current = json.loads(target.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if current.get("hooks") and (other := strip_manifest(current)) != current:
                _write_json(plan, target, other, f"{harness} hooks without benchbook")
    plan.remove(config.state_dir(), "the state directory (spool, hook log, notes)")
    if root is not None:
        local = config.local_dir(root)
        if local.is_dir():
            untracked, why = _untracked(root, local.name)
            if untracked:
                plan.remove(local, "this checkout's benchbook folder")
            else:
                plan.done.append(f"kept {local}: {why}")
        _unexclude(plan, root, local.name)
    if purge:
        _purge_database(plan)
    else:
        plan.done.append("kept the embedded database (benchbook uninstall --purge removes it)")
    plan.done.append("last: uv tool uninstall benchbook")
    return plan


def _uninstall_plugins(plan: Plan, root: Path | None) -> None:
    """The Claude Code plugins that are installed, each in its scope. Another checkout's install and one a repository
    shares through its committed settings are named, not removed."""
    found = installed()
    if found is None:  # the list cannot be read: try every plugin
        for plugin in (*PLUGINS, LEGACY_PLUGIN):
            plan.run(["claude", "plugin", "uninstall", plugin], optional=True)
        plan.done.append(f"{list_file()} cannot be read, so a plugin installed with --scope local may be left: in its "
                         "checkout, claude plugin uninstall <plugin> --scope local")
        return
    ours = [i for i in found if i.applies_to(root) and i.scope not in ("project", "managed")]
    off = {i.plugin for i in ours if plan.run(i.command("uninstall"), optional=True,
                                              cwd=i.project if i.scope == "local" else None) and i.scope == "local"}
    for i in (i for i in found if i not in ours):
        if i.scope == "managed":
            plan.done.append(f"kept {i.plugin}: installed by your organisation's managed settings")
            continue
        of = f" of {i.project}" if i.project is not None else ""
        if i.scope == "local" and i.plugin in off and _same_repository(i.project, root):
            of += (" and now turned off there too (Claude Code keeps one local settings file for a main worktree and "
                   "its linked ones)")
        how = "that folder is gone: run this, then delete the folder again" if i.gone else "to remove it"
        plan.done.append(f"kept {i.plugin}, installed in the {i.scope} scope{of}; {how}: {i.line('uninstall')}")
    if not found:
        plan.done.append("no benchbook plugin is installed in Claude Code")


def _same_repository(a: Path | None, b: Path | None) -> bool:
    return a is not None and b is not None and (main := main_worktree(a)) is not None and main == main_worktree(b)


def _untracked(root: Path, name: str) -> tuple[bool, str]:
    """(True, "") only when git answers, and answers that it tracks nothing under root/name. A failing git (outside
    a repository, a corrupt index) is no answer: the folder may hold tracked files."""
    try:
        p = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", name], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
    except OSError as e:
        return False, f"git could not be run ({e}), so whether it is tracked is unknown"
    if p.returncode != 0:
        err = (p.stderr or p.stdout).strip().splitlines()
        return False, (f"git ls-files failed (exit {p.returncode}{': ' + err[0][:200] if err else ''}), so whether it "
                       "is tracked is unknown")
    if p.stdout.strip("\0"):
        return False, "git tracks files in it"
    return True, ""


def _purge_database(plan: Plan) -> None:
    """--purge: remove the embedded cluster, only when the data directory is one and its server is
    confirmed stopped. BENCHBOOK_DATA_DIR can name any directory; a directory that is not a cluster is kept."""
    from ..db.conn import data_dir, is_cluster, stop_embedded

    d = data_dir()
    if not d.exists() and not d.is_symlink():
        plan.done.append(f"no embedded database at {d}")
        return
    if d.is_symlink() or not is_cluster(d):
        plan.done.append(f"kept {d}: not a PostgreSQL data directory, so --purge leaves it")
        return
    if plan.dry_run:
        plan.done.append(f"would stop the embedded database in {d}")
        plan.remove(d, "the embedded database")
        return
    try:
        if not stop_embedded(d):
            plan.done.append(f"kept {d}: the PostgreSQL data directory could not be confirmed before stopping it")
            return
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the cluster is not known to be stopped
        plan.done.append(f"kept the embedded database {d}: its server was not confirmed stopped "
                         f"({type(e).__name__}: {str(e).strip()[:300]}); run benchbook db stop, then --purge again")
        return
    plan.done.append(f"stopped the embedded database in {d}")
    plan.remove(d, "the embedded database")


def _unexclude(plan: Plan, root: Path, name: str) -> None:
    p = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-path", "info/exclude"], capture_output=True,
                       text=True)
    if p.returncode != 0:
        return
    path = Path(p.stdout.strip())
    path = path if path.is_absolute() else root / path
    if not path.is_file():
        return
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    keep = [x for x in lines if x.strip() not in (f"/{name}/", f"{name}/", f"/{name}", name)]
    if len(keep) == len(lines):
        return
    if plan.dry_run:
        plan.done.append(f"would remove the {name}/ line from {path}")
        return
    path.write_text("".join(keep), encoding="utf-8")
    plan.done.append(f"removed the {name}/ line from {path}")
