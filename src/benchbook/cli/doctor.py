"""`benchbook doctor` checks for the Claude Code connection. Each failing check carries the one command that fixes it.

Claude Code starts `benchbook mcp` and `benchbook hook` itself, with its own PATH and the `env` of its settings
files. When those differ from the shell the user tests in, the MCP server does not connect or every hook is skipped
(the plugin's script notes it in missing-cli and exits 0), and Claude Code does not say why. These checks compare
the two sides.
"""
from __future__ import annotations

import itertools
import json
import os
import re
import shlex
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import config
from ..entry import HOOK_EVENTS
from .plugins import LEGACY_PLUGIN, PLUGIN, PLUGINS, Installed, claude_dir, installed, list_file, main_worktree

ENV_KEYS = ("BENCHBOOK_DATABASE_URL", "BENCHBOOK_DATA_DIR", "BENCHBOOK_PROJECT")
# values doctor compares but never prints: a database URL can carry a password
SECRET_KEYS = {"BENCHBOOK_DATABASE_URL"}
RECENT_SECONDS = 24 * 3600
# hook.log lines that mean a report did not reach the ledger (see hooks/spooler.py)
FAILURE_MARKERS = ("failed", "not captured", "moved to", "quarantined", "cannot read")
INFORMATIONAL_HOOK_LOG = re.compile(
    r"^[\w-]+: (?:queued |observed |blocked piece |allowed: |out-of-scope findings: |recorded: |adopted )"
)
# hook.log lines of the last 24 hours can come from the build before the rename
NO_PROJECT = re.compile(r"no (?:benchbook|assay) project for (.+?)(?: \(|$)")
SPOOL_KEY = re.compile(r"/spool/([0-9a-f]{64})\b")
# a queued report older than this was not drained by the background processor (its retries take about a minute)
STUCK_SECONDS = 300
# hook commands the plugin runs since 0.1.3 (hooks/checks.py); an installed copy without them is older
CHECK_HOOKS = ("benchbook hook bash-result", "benchbook hook task-completed")
# 0.2 plugins run every hook through a shim in the plugin root; read as `benchbook hook EVENT`
SHIM = re.compile(r'^"?\$\{CLAUDE_PLUGIN_ROOT\}/bin/benchbook-hook"?\s+')
CHERRY_PICK_GATE = "Bash(git cherry-pick *)"  # the merge gate's second `if`, since plugin 0.2.7
MISSING_CLI = "missing-cli"  # written by the shim when no benchbook command is on PATH


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str | None = None
    warn: bool = False  # ok, but worth acting on: printed WARN, and doctor still exits 0


@dataclass(frozen=True)
class HookHealth:
    spool: Path
    log: Path
    pending: int
    dead: int
    stuck: int
    failures: int
    last_failure: str | None


def _read_json(p: Path) -> dict[str, Any]:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def settings_files(root: Path) -> list[Path]:
    """Claude Code settings that can carry `env` and `enabledPlugins`, lowest precedence first."""
    return [claude_dir() / "settings.json", root / ".claude" / "settings.json",
            root / ".claude" / "settings.local.json"]


def _effective(root: Path, section: str, key: str) -> tuple[Any, Path | None]:
    """The value Claude Code uses for settings[section][key] and the file it comes from."""
    value: Any = None
    source: Path | None = None
    for f in settings_files(root):
        sec = _read_json(f).get(section)
        if isinstance(sec, dict) and key in sec:
            value, source = sec[key], f
    return value, source


def _claude_path(root: Path) -> tuple[str, Path | None]:
    """The PATH Claude Code starts commands with, and the settings file it comes from when one sets it."""
    env_path, source = _effective(root, "env", "PATH")
    return str(env_path) if env_path else os.environ.get("PATH", ""), source


def check_path(root: Path) -> Check:
    path, source = _claude_path(root)
    where = f"PATH from {source}" if source else "PATH"
    exe = shutil.which("benchbook", path=path)
    if exe:
        # Only the path: the PATH can come from a repository's settings file, so the binary it finds is not
        # trusted enough to run. `benchbook build` above is the version of the benchbook running this check.
        return Check("benchbook on PATH", True, exe)
    return Check("benchbook on PATH", False,
                 f"`benchbook` is not on the {where} Claude Code starts `benchbook mcp` and `benchbook hook` from",
                 "uv tool update-shell, then open a new terminal and restart Claude Code (if `uv tool list` has no "
                 "benchbook: uv tool install benchbook)")


def _manual_install(root: Path) -> str | None:
    """The name of the benchbook server in the repository's .mcp.json (`assay` in one written before the rename)."""
    servers = _read_json(root / ".mcp.json").get("mcpServers")
    if not isinstance(servers, dict):
        return None
    if config.NAME in servers:
        return config.NAME
    words = _server_words(servers.get(config.LEGACY_NAME))
    return config.LEGACY_NAME if any(args[:1] == ["mcp"] for _, args in _calls(words, config.NAME)) else None


def _enabled(root: Path, plugin: str) -> str | None:
    """The scope whose settings turn the plugin on in the checkout at root, None when it is off. In a linked worktree
    the main worktree's settings.local.json comes last, above the worktree's own: what it says, on or off, counts
    (2.1.335)."""
    value, source = _effective(root, "enabledPlugins", plugin)
    scope = dict(zip(settings_files(root), ("user", "project", "local"), strict=True)).get(source or Path())
    if (main := main_worktree(root)) is not None:
        local = _read_json(main / ".claude" / "settings.local.json").get("enabledPlugins")
        if isinstance(local, dict) and plugin in local:
            value, scope = local[plugin], "local"
    return scope if value is True else None


def _loaded(root: Path) -> list[Installed]:
    """The installs Claude Code can load in the checkout at root. The settings decide, not where the install was made: a
    plugin enabled here runs also when every install of it was made from another checkout (a linked worktree's)."""
    found = installed() or []
    out = []
    for plugin in dict.fromkeys(i.plugin for i in found):
        entries = [i for i in found if i.plugin == plugin]
        here = [i for i in entries if i.applies_to(root)]
        if not here and _enabled(root, plugin):  # made from another checkout: this repository's main worktree first
            main = main_worktree(root)
            here = ([i for i in entries if main is not None and i.applies_to(main)]
                    or [i for i in entries if i.project is not None and not i.gone] or entries)
        out += here
    return out


def check_plugin(root: Path) -> Check:
    if installed() is None:
        return Check("claude code plugin", False, f"{list_file()} cannot be read, so which plugins are installed is "
                                                  "unknown", "repair that file or restore a copy of it: it lists every "
                                                             "plugin, not only benchbook's")
    here = {i.plugin for i in _loaded(root)}

    def state(plugin: str) -> tuple[bool, bool]:
        return plugin in here, _enabled(root, plugin) is not None

    has, enabled = state(PLUGIN)
    if has and enabled:
        return Check("claude code plugin", True, f"{PLUGIN} installed and enabled")
    if server := _manual_install(root):
        return Check("claude code plugin", True, f"manual install (.mcp.json has a server named {server})")
    if all(state(LEGACY_PLUGIN)):
        return Check("claude code plugin", False,
                     f"{PLUGIN} is {'installed but not enabled' if has else 'not installed'}; {LEGACY_PLUGIN}, from "
                     "before the rename, is enabled in its place", "the steps of `assay command` below")
    if has:
        return Check("claude code plugin", False, f"{PLUGIN} is installed but not enabled",
                     f"claude plugin enable {PLUGIN}")
    return Check("claude code plugin", False, f"{PLUGIN} is not installed",
                 f"claude plugin marketplace add Jake-Network/benchbook && claude plugin install {PLUGIN}")


def _norm(key: str, v: str | None) -> Any:
    """The value as the database target it selects, so that equal targets written differently compare equal.
    Raises ValueError for a value that names no target."""
    if not v:
        return None
    if key == "BENCHBOOK_DATA_DIR":
        try:
            return str(Path(v).expanduser().resolve())
        except RuntimeError as e:  # ~name of a user that does not exist
            raise ValueError(f"cannot expand {v!r}: {e}") from e
    if key == "BENCHBOOK_DATABASE_URL":
        from psycopg.conninfo import conninfo_to_dict

        try:
            parts = conninfo_to_dict(v.strip())
        except Exception as e:  # noqa: BLE001 (never echo the value: it can carry a password)
            raise ValueError("not a valid connection string") from e
        # the server and database it reaches; the password does not change the target
        return sorted((k, str(val)) for k, val in parts.items() if k != "password")
    return v.strip()


def _shown(key: str, v: str | None) -> str:
    if not v:
        return "(unset)"
    return "(set, not shown)" if key in SECRET_KEYS else v


def _legacy_key(key: str) -> str:
    return config.LEGACY_ENV_PREFIX + key[len(config.ENV_PREFIX):]


def _claude_env(root: Path, key: str) -> tuple[Any, Path | None, str]:
    """Claude Code's value for a BENCHBOOK_* variable, the settings file it comes from and the name it is set
    under: benchbook reads the pre-rename ASSAY_* name when the new one is not set."""
    raw, source = _effective(root, "env", key)
    if not raw:
        old, old_source = _effective(root, "env", _legacy_key(key))
        if old:
            return old, old_source, _legacy_key(key)
    return raw, source, key


def _shell_env(key: str) -> tuple[str | None, str]:
    """This shell's value for a BENCHBOOK_* variable and the name it is set under."""
    used = config.env_name(key[len(config.ENV_PREFIX):])
    return (os.environ[used], used) if used else (None, key)


def check_env(root: Path) -> list[Check]:
    out: list[Check] = []
    url_claude = _claude_env(root, "BENCHBOOK_DATABASE_URL")[0]
    url_shell = _shell_env("BENCHBOOK_DATABASE_URL")[0]
    for key in ENV_KEYS:
        raw, source, claude_name = _claude_env(root, key)
        claude = None if raw is None else str(raw)
        shell, shell_name = _shell_env(key)
        old_names = [f"{name} ({side})" for name, side in ((shell_name, "shell"), (claude_name, "Claude Code"))
                     if name != key]
        renamed = (f"; set as {' and '.join(old_names)}, the name before the rename: rename to {key}"
                   if old_names else "")
        target = source or settings_files(root)[0]
        where = f" ({source})" if source else ""
        try:
            n_shell = _norm(key, shell)
        except ValueError as e:
            out.append(Check(key, False, f"shell value: {e}", f"export {key}=<a valid value> in your shell profile"))
            continue
        try:
            n_claude = _norm(key, claude)
        except ValueError as e:
            out.append(Check(key, False, f"Claude Code value{where}: {e}",
                             f'fix "env".{key} in {target}, then restart Claude Code'))
            continue
        if n_claude == n_shell:
            shown = "set, not shown" if key in SECRET_KEYS and shell else (shell or "unset")
            out.append(Check(key, True, f"{shown} (shell and Claude Code){renamed}"))
            continue
        if key == "BENCHBOOK_DATA_DIR" and url_shell and url_claude:
            # both sides use a server, so the embedded data directory is not used (BENCHBOOK_DATABASE_URL is checked)
            out.append(Check(key, True, "not used: BENCHBOOK_DATABASE_URL is set in the shell and Claude Code"))
            continue
        detail = f"shell {_shown(key, shell)}, Claude Code {_shown(key, claude)}{where}{renamed}"
        if key in SECRET_KEYS:
            if shell and claude:
                detail = "Claude Code uses a different database than this shell: " + detail
            fix = (f'set "env": {{"{key}": "<the {key} value of your shell>"}} in {target}, then restart '
                   "Claude Code" if shell
                   else f"export {key}='<the value in {target}>'   (add it to your shell profile)")
        else:
            fix = (f'set "env": {json.dumps({key: shell})} in {target}, then restart Claude Code' if shell
                   else f"export {key}={shlex.quote(claude or '')}   (add it to your shell profile)")
        out.append(Check(key, False, detail, fix))
    return out


def _parse_ts(line: str) -> float | None:
    try:
        return time.mktime(time.strptime(line[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def _counts(msg: str, root: Path) -> bool:
    """A "no benchbook project" line from another repository is expected when the plugin is installed for the user and
    Claude Code runs elsewhere; only one from this repository means a report was lost here."""
    if INFORMATIONAL_HOOK_LOG.match(msg) or not any(m in msg for m in FAILURE_MARKERS):
        return False
    if m := NO_PROJECT.search(msg):
        where = Path(m.group(1))
        return where == root or root in where.parents
    return True


def _spool_key(msg: str) -> str | None:
    """The spool (one per database target) a hook.log line is about, or None for a line about no spool in
    particular (a report that was never queued)."""
    m = SPOOL_KEY.search(msg)
    return m.group(1) if m else None


def hook_health(root: Path) -> HookHealth:
    """For this shell's database: failure lines in hook.log since the later of 24 hours ago and the last clean
    replay of its spool, and the reports still waiting in that spool (dead/, or queued and not drained). hook.log
    is shared by every database: a line about another database's spool does not count, and a replay of another
    spool settles nothing here."""
    from ..hooks.spooler import _spool_dir, _state_dir

    log = _state_dir() / "hook.log"
    spool = _spool_dir()
    mine = spool.name
    since = time.time() - RECENT_SECONDS
    failures: list[tuple[str | None, str]] = []
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        ts = _parse_ts(line)
        if ts is None or ts < since:
            continue
        msg = line[20:]
        key = _spool_key(msg)
        if key not in (None, mine):
            continue
        if msg.startswith("replay") and "dead 0; still queued 0" in msg:
            # a clean replay of this spool settles what came before it; a replay line that names no spool (an
            # older build) settles only the lines that name none either
            failures = [] if key == mine else [f for f in failures if f[0] is not None]
        elif _counts(msg, root):
            failures.append((key, line))
    dead = spool / "dead"
    n_dead = len(list(dead.glob("*.json"))) if dead.is_dir() else 0
    now = time.time()
    n_pending = n_stuck = 0
    for p in spool.glob("*.json") if spool.is_dir() else []:
        try:
            n_stuck += now - p.stat().st_mtime > STUCK_SECONDS
        except OSError:
            continue
        n_pending += 1
    return HookHealth(spool, log, n_pending, n_dead, n_stuck, len(failures), failures[-1][1] if failures else None)


def check_hook_log(root: Path) -> Check:
    h = hook_health(root)
    if not h.failures and not h.dead and not h.stuck:
        return Check("hook failures", True, f"none in the last 24h; nothing overdue in {h.spool} ({h.log})")
    detail = (f"{h.failures} failure line(s) in the last 24h, {h.dead} report(s) in {h.spool / 'dead'}, "
              f"{h.stuck} report(s) queued for over {STUCK_SECONDS // 60} min in {h.spool}")
    if h.last_failure:
        detail += f"\n      last: {h.last_failure[:200]}"
    return Check("hook failures", False, detail, f"read {h.log}, fix the cause, then run: benchbook hook replay")


def _observed_since(path: Path, since: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
            ts = datetime.strptime(str(row["ts"]), "%Y-%m-%dT%H:%M:%S%z").timestamp()
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(row, dict) and ts >= since:
            out.append(row)
    return out


def check_harness_input() -> Check | None:
    """For this shell's database: declared check runs another harness's hook observed in the last 24 hours whose
    input was not shaped as that harness documents (hooks/harnesses.py), i.e. as the stored fixtures are. The line names
    the harness version where the input carries one (Cursor's cursor_version) next to the fixtures' version. None
    when no such harness observed anything."""
    from ..hooks.checks import OBSERVED
    from ..hooks.harnesses import CLAUDE_CODE, FIXTURE_VERSIONS
    from ..hooks.spooler import _spool_dir

    path = _spool_dir() / OBSERVED
    rows = [r for r in _observed_since(path, time.time() - RECENT_SECONDS)
            if r.get("harness") not in (None, CLAUDE_CODE)]
    if not rows:
        return None
    seen: dict[str, list[int]] = {}  # "harness version": [runs, runs with an unexpected input]
    for r in rows:
        key = f"{r['harness']} {r.get('harness_version') or '(no version in its input)'}"
        n = seen.setdefault(key, [0, 0])
        n[0] += 1
        n[1] += r.get("input_shape") == "unexpected"
    bad = {k: v for k, v in seen.items() if v[1]}
    if not bad:
        return Check("harness hook input", True,
                     "; ".join(f"{k}: {v[0]} check run(s) read" for k, v in sorted(seen.items())) + f" ({path})")
    fixtures = ", ".join(f"{h} {v}" for h, v in FIXTURE_VERSIONS.items())
    detail = ("; ".join(f"{k}: {v[1]} of {v[0]} check run(s) sent a hook input benchbook cannot read"
                        for k, v in sorted(bad.items()))
              + f" (the stored fixtures are of {fixtures}; see the reason in {path})")
    return Check("harness hook input", False, detail,
                 "run the checks through `benchbook check run NAME` (it reads no hook input) until a benchbook "
                 "release reads this version: uv tool upgrade benchbook")


def _hook_commands(hooks: dict[str, Any]) -> set[str]:
    """Every command an installed hooks.json runs."""
    out: set[str] = set()
    for entries in hooks.values():
        for e in entries if isinstance(entries, list) else []:
            for h in e.get("hooks", []) if isinstance(e, dict) else []:
                cmd = h.get("command") if isinstance(h, dict) else None
                if isinstance(cmd, str):
                    out.add(SHIM.sub(f"{config.NAME} hook ", cmd.strip()))  # 0.2: the plugin runs bin/benchbook-hook
    return out


def check_hook_cli() -> Check | None:
    """The plugin's shim (bin/benchbook-hook) notes in missing-cli each hook it skipped because no benchbook command
    was on PATH: the hooks ran, and recorded nothing."""
    from ..config import state_dir

    found = [p for p in (state_dir() / MISSING_CLI, *(claude_dir() / "plugins" / "data").glob(f"*/{MISSING_CLI}"))
             if p.is_file()]
    if not found:
        return None
    lines = [x for p in found for x in p.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    detail = f"{len(lines)} hook run(s) found no benchbook command on PATH ({found[0]}); nothing was recorded for them"
    if (cli := shutil.which("benchbook")) is not None:
        # The CLI is here now: what is left is the record, or a PATH the harness does not share with this shell.
        return Check("hook cli", False, f"{detail}; benchbook is on this shell's PATH now ({cli})",
                     f"start Claude Code from a shell where `command -v benchbook` finds it, then remove {found[0]}")
    return Check("hook cli", False, detail,
                 "uv tool install benchbook "
                 f"(then remove {found[0]})")


def _outdated(path: Path) -> str | None:
    """Why the hooks of an installed copy of the plugin are too old, None when they are not or cannot be read."""
    hooks = _read_json(path / "hooks" / "hooks.json").get("hooks")
    if not isinstance(hooks, dict):
        return None
    entries = hooks.get("SubagentStop")
    if isinstance(entries, list) and any(isinstance(e, dict) and e.get("matcher") not in (None, "", "*")
                                         for e in entries):
        return "runs the hook only for its own worker, so BENCHBOOK_HOOK_AGENTS cannot add other subagents"
    if missing := sorted(set(CHECK_HOOKS) - _hook_commands(hooks)):
        return (f"predates 0.1.3 and does not run {' or '.join(f'`{m}`' for m in missing)}, so declared check runs are "
                "not recorded and task completions are not gated")
    if not any(isinstance(h, dict) and h.get("if") == CHERRY_PICK_GATE
               for e in hooks.get("PreToolUse") or [] if isinstance(e, dict) for h in e.get("hooks") or []):
        return ("predates 0.2.7, so a lead's git cherry-pick of a reported commit does not wait for its re-run's "
                "verdict")
    return None


def _update_line(i: Installed, root: Path) -> str:
    if i.plugin == LEGACY_PLUGIN:
        return "Run benchbook doctor in that checkout to replace it"
    if i.gone and (scope := _enabled(root, i.plugin)):  # it runs here: install it here, in the scope that turns it on
        return (f"cd {shlex.quote(str(root))} && claude plugin marketplace update benchbook && "
                f"claude plugin install {PLUGIN} --scope {scope}")
    return f"claude plugin marketplace update {i.plugin.split('@')[1]} && {i.line('update')}"


def check_plugin_hooks(root: Path) -> list[Check]:
    """Claude Code keeps an installed plugin version's files until the plugin is updated, so an older install keeps
    its older hooks: before 0.1.1 the SubagentStop matcher ran the hook only for benchbook-worker, whatever
    BENCHBOOK_HOOK_AGENTS says; before 0.1.3 no hook saw Bash results or task completions; before 0.2.7 the merge gate
    did not hold a git cherry-pick. A plugin the settings turn off here runs no hooks, so its age is no failure (an
    organisation turns on a managed one in settings that are not read here). Another checkout's install does not run
    here either: an outdated one is only named."""
    stale: list[tuple[Installed, str]] = []
    loaded = _loaded(root)
    for i in installed() or []:
        if i.plugin == LEGACY_PLUGIN and i in loaded:
            continue  # check_assay_command
        if i.plugin in (PLUGIN, LEGACY_PLUGIN) and i.path is not None and (why := _outdated(i.path)) is not None:
            stale.append((i, why))
    out = []
    if here := [(i, why) for i, why in stale if i in loaded and (i.scope == "managed" or _enabled(root, i.plugin))]:
        i, why = here[0]
        out.append(Check("plugin hooks", False, f"the installed plugin ({i.path}) {why}",
                         f"{_update_line(i, root)}, then restart Claude Code"))
    if other := [i for i, _ in stale if i not in loaded]:
        i = other[0]
        do = (f"That folder is gone; to drop the entry, run this, then delete the folder again: {i.line('uninstall')}"
              if i.gone else _update_line(i, root))
        more = f" (and {len(other) - 1} more)" if len(other) > 1 else ""
        out.append(Check("other checkouts", True, f"an older {i.plugin} is installed for {i.project}{more}; it does "
                                                  f"not run here. {do}"))
    return out


def check_pin(url: str, root: Path) -> Check | None:
    """The project's newest pin against the working tree's config.toml. check verify runs that pin when the merge-base
    has no config.toml, so a config.toml edited after it (a [verify] copy added, say) is not what runs, and a failure
    it causes reads like the piece's. None outside a code project with [checks], or when the newest pin was not taken
    from config.toml, or when config.toml is committed at the merge-base of HEAD and the base check verify reads
    ([guard] base, else origin/main), which is where a piece branched from HEAD is verified. Staging it, committing it
    on a branch alone or on the base after HEAD branched changes nothing for verify, so none hides the line."""
    import subprocess

    import psycopg
    from psycopg.rows import dict_row

    from ..checks.declarations import PROJECT_PIN, pin_from_row, pin_hash, pin_query
    from ..core.ids import short

    cfg = config.load(root)
    if not cfg.project or not cfg.checks or cfg.path is None:
        return None
    from ..checks.gitrepo import _Unreadable, config_at, toplevel
    from ..checks.verify import DEFAULT_BASE
    from ..errors import BenchbookError

    try:
        repo = toplevel(cfg.path.parent)
        mb = subprocess.run(["git", "-C", str(repo), "merge-base", "HEAD", cfg.guard_base or DEFAULT_BASE],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10).stdout.strip()
        if mb and config_at(repo, mb) is not None:
            return None
    except BenchbookError:  # not a git repository: check verify cannot run here
        return None
    except _Unreadable:  # committed but not TOML: check verify reports that itself
        return None
    sql, params = pin_query(cfg.project, PROJECT_PIN)
    with psycopg.connect(url, connect_timeout=10, row_factory=dict_row) as c:
        rows = c.execute(sql, params).fetchall()
    pin = next((p for r in rows if (p := pin_from_row(r, PROJECT_PIN)) is not None), None)
    if pin is None or pin.source != "config":
        return None
    if pin_hash(cfg.checks, cfg.guard_paths, cfg.verify.table()) == pin.sha256:
        return Check("checks pin", True, f"{short('claim', pin.id)} matches {cfg.path}")
    return Check("checks pin", False, f"{cfg.path} changed after pin {short('claim', pin.id)}; check verify still "
                                      "runs the pin", "benchbook --agent lead check pin")


# Failed re-runs of the last SERVICE_DAYS days, for check_service_probe.
SERVICE_DAYS = 7
# Re-runs only (an implementer's own run, metrics.via, is not one): what an outage refutes.
_RECENT_FAILURES = """
SELECT e.config ->> 'piece' AS piece, e.metrics ->> 'failure_signature' AS signature, e.metrics
FROM benchbook.experiments_valid e
WHERE e.project_id = %s AND e.created_at >= now() - make_interval(days => %s)
  AND e.metrics ->> 'failure_signature' IS NOT NULL AND e.config ->> 'piece' IS NOT NULL
  AND e.metrics -> 'via' IS NULL"""


def probes_a_service(prepare: str) -> bool:
    """Whether a [verify] prepare runs a command that checks a service: docker compose ps, pg_isready, redis-cli or
    mysqladmin ping, nc -z, curl --fail, wget, or a shell's /dev/tcp. Read by command, so a word in an echo or a
    comment does not count."""
    for step in re.split(r"&&|\|\||;|\||\n", prepare):
        try:
            words = shlex.split(step, comments=True)
        except ValueError:
            continue
        while words and (re.fullmatch(r"[A-Za-z_]\w*=.*", words[0]) or words[0] in ("timeout", "command", "exec")
                         or (words[0].replace(".", "").isdigit())):
            words = words[1:]  # VAR=x cmd, timeout 5 cmd
        if not words:
            continue
        cmd, rest = os.path.basename(words[0]), words[1:]
        if ((cmd == "docker" and rest[:1] == ["compose"] and "ps" in rest) or (cmd == "docker-compose" and "ps" in rest)
                or cmd in ("pg_isready", "wget") or (cmd in ("redis-cli", "mysqladmin") and "ping" in rest)
                or (cmd == "nc" and any(w.startswith("-") and "z" in w for w in rest))
                or (cmd == "curl" and any(w in ("--fail", "-f") or (re.fullmatch(r"-[a-zA-Z]+", w) and "f" in w)
                                          for w in rest))
                or (cmd in ("bash", "sh") and "/dev/tcp/" in step)):
            return True
    return False


def check_service_probe(url: str, root: Path) -> Check | None:
    """Work order 6, W5: GROUP_PIECES pieces or more failed one environment suspected failure in the last week and
    [verify] prepare checks no service, so the next outage will refute pieces again. A warning with the probe to add:
    the compose file's services when there is one (checks/proposals.py), else the docs."""
    import psycopg
    from psycopg.rows import dict_row

    from ..checks.proposals import compose_services
    from ..packs.code.brief import failing_base, suspected_signatures

    cfg = config.load(root)
    if not cfg.project or not cfg.checks or cfg.path is None:
        return None
    prepare = cfg.verify.prepare or ""
    if probes_a_service(prepare):
        return None
    with psycopg.connect(url, connect_timeout=10, row_factory=dict_row) as c:
        # a failure the piece's recorded base has too is the base's, not a service's
        rows = [r for r in c.execute(_RECENT_FAILURES, (cfg.project, SERVICE_DAYS)).fetchall()
                if not failing_base(r["metrics"])]
    suspected = suspected_signatures((r["piece"], r["signature"]) for r in rows)
    if not suspected:
        return None
    n = len({r["piece"] for r in rows if r["signature"] in suspected})
    compose = compose_services(cfg.path.parent.parent)
    if compose is not None and (compose.services or compose.profiled):
        line = compose.line(prepare, compose.services or compose.profiled)
        how = (f"in {cfg.path}, [verify] prepare = {json.dumps(line)} (keep the services the tests use"
               + ("; <project>: the name `docker compose ls` shows" if compose.project is None else "") + ")")
    else:
        how = (f"end [verify] prepare in {cfg.path} with a check of each service the tests use "
               "(docs/code-verify.md, \"Environment failures\")")
    how += ("; then commit config.toml, or run `benchbook --agent lead check pin` where it is not committed at the "
            "base (check verify runs the pin there)")
    return Check("service probe", True, f"{n} pieces failed one environment suspected failure in the last "
                 f"{SERVICE_DAYS} days and [verify] prepare checks no service: {how}", warn=True)


def _calls(words: list[str], name: str) -> Iterator[tuple[str | None, list[str]]]:
    """Each call of the command `name` in a command line, also in a script given to a shell's -c: the program (None
    behind another one, `python -m assay` or `uv run assay`, where PATH does not say which runs) and its arguments
    without the CLI's global options, which it takes anywhere: --project, --agent and --json."""
    for n, word in enumerate(words):
        before = words[n - 1] if n else ""
        if re.fullmatch(r"-\w*c", before):
            yield from _calls(_words(word), name)
        if Path(word).name != name or before in ("--project", "--agent") or before.startswith("-") and "/" in word:
            continue  # not it, or an option's value: a folder of that name
        rest = list(itertools.takewhile(lambda w: not w or w.strip("();<>|&"), words[n + 1:]))  # up to an operator
        args: list[str] = []
        while rest:
            if rest[0] in ("--project", "--agent"):
                rest = rest[2:]
                continue
            if rest[0] != "--json" and not rest[0].startswith(("--project=", "--agent=")):
                args.append(rest[0])
            rest = rest[1:]
        yield word if n == 0 else None, args


def _old_hook(command: str) -> bool:
    """Whether a hook runs the pre-rename CLI's `assay hook EVENT`; the events' names are benchbook's own."""
    return any(args[:1] == ["hook"] and args[1:2] and args[1] in HOOK_EVENTS
               for _, args in _calls(_words(command), config.LEGACY_NAME))


def _old_server(server: Any, path: str) -> bool | None:
    """Whether one mcpServers entry is the pre-rename CLI's `assay mcp [--toolset SET]`. Other products install an
    `assay` with an `mcp` of its own, so it is ours when it names a tool set or an ASSAY_* variable, or when PATH leads
    to the old build's script. None when nothing shows whose it is."""
    words = _server_words(server)
    calls = [(program, args) for program, args in _calls(words, config.LEGACY_NAME)
             if re.fullmatch(r"mcp(?: --toolset[ =](?:worker|orchestrator|all))?", " ".join(args))]
    if not calls:
        return False
    env = server.get("env")
    named = [*(env if isinstance(env, dict) else ()), *re.findall(r"\w+(?==)", " ".join(words))]
    return (any(len(args) > 1 or program is not None and _old_build(shutil.which(program, path=path))
                for program, args in calls)
            or any(v.startswith(config.LEGACY_ENV_PREFIX) for v in named) or None)


def _old_build(script: str | None) -> bool:
    """Whether a console script is that of a build which had the `assay` command. It is read, never run."""
    try:
        text = Path(script).read_bytes()[:4096] if script else b""
    except OSError:
        return False
    return re.search(rb"^from (?:assay|benchbook)\.entry import ", text, re.M) is not None


def _words(command: str) -> list[str]:
    """Shell words, with operators as words of their own."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def _server_words(server: Any) -> list[str]:
    """The command line of one mcpServers entry; empty for a server that is not a command."""
    if not isinstance(server, dict) or not isinstance(server.get("command"), str):
        return []
    args = server.get("args")
    return [server["command"], *(map(str, args) if isinstance(args, list) else ())]


def _claude_json() -> Path:
    """Where `claude mcp add` keeps the servers of the user scope and of each project's local scope."""
    own = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(own) if own else Path.home()) / ".claude.json"


# The MCP tools' names before the rename: another package's server can be named assay too.
OLD_TOOLS = re.compile(r"\bmcp__\w*assay__assay_(?:brief|cancel_task|check_tried|complete_task|create_tasks|decide|get|"
                       r"heartbeat|link|next_task|propose_claim|record_experiment|search|sql|status)\b")


def _plugin_steps(root: Path, scope: str) -> list[str]:
    """What replaces the pre-rename plugin in the checkout at root, in the scope whose settings turn it on there. An
    install made from another checkout stays as it is: the plugin is turned off here only. Then the installs of deleted
    folders, which no checkout's doctor would name."""
    old = [i for i in installed() or [] if i.plugin == LEGACY_PLUGIN]
    here = shlex.quote(str(root))
    mine = next((i for i in old if (i.scope or "user") == scope and i.applies_to(root)), None)
    return [" && ".join([f"cd {here}", f"claude plugin marketplace add Jake-Network/benchbook --scope {scope}",
                         *(f"claude plugin install {p} --scope {scope}" for p in PLUGINS)]),
            "when that succeeded: " + (mine.line("uninstall") if mine else
                                       f"cd {here} && claude plugin disable {LEGACY_PLUGIN} --scope {scope}"),
            *(f"its entry for a deleted folder; run this, then delete the folder again: {i.line('uninstall')}"
              for i in old if i.gone)]


EDIT_SERVER = ("name it `benchbook` (another free name if that is taken; the shipped worker's tools are named after "
               "`benchbook`) and write `benchbook` for `assay` in its command; its other arguments and its environment "
               "stay")


def check_assay_command(root: Path) -> list[Check]:
    """What still calls `assay`, the command's name before the rename, in the plugins, the Claude Code settings and MCP
    servers, and this repository's .mcp.json. benchbook no longer installs it: the hook or the MCP server does not
    start, or another package's `assay` runs in its place. A worker definition that allows only the old tool names is
    named as well. A server that can as well be another product's is only named, and fails nothing."""
    found: list[str] = []
    steps: list[str] = []
    unsure: list[str] = []
    path = _claude_path(root)[0]
    if any(i.plugin == LEGACY_PLUGIN for i in _loaded(root)) and (on := _enabled(root, LEGACY_PLUGIN)):
        found.append(f"the plugin {LEGACY_PLUGIN}")
        steps += _plugin_steps(root, on)
    own = _read_json(_claude_json())
    projects = own.get("projects")
    # a linked worktree's local scope is the main worktree's (2.1.335)
    local = projects.get(str((main_worktree(root) or root).resolve())) if isinstance(projects, dict) else None
    for scope, source, table in (("project", root / ".mcp.json", _read_json(root / ".mcp.json")),
                                 ("user", _claude_json(), own), ("local", _claude_json(), local)):
        servers = table.get("mcpServers") if isinstance(table, dict) else None
        for name, server in servers.items() if isinstance(servers, dict) else ():
            what = f"the MCP server {name} in {source} ({scope} scope)"
            if old := _old_server(server, path):
                found.append(what)
                steps.append(f"{what}: {EDIT_SERVER}")
            elif old is None:
                unsure.append(what)
    for f in sorted((root / ".claude" / "agents").glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:  # a dangling link, a folder named x.md
            continue
        if OLD_TOOLS.search(text):
            found.append(f"{f} (its tools are the old server's)")
            steps.append("take the manual install's worker and skill files again (docs/claude-code.md, \"Install by "
                         "hand\") and delete the old ones")
    for f in settings_files(root):
        if any(_old_hook(c) for c in _commands(_read_json(f).get("hooks"))):
            found.append(f"a hook in {f}")
            steps.append(f"in {f}, write `benchbook hook` for `assay hook`")
    out = []
    if found:
        steps += ["restart Claude Code",
                  "if `uv tool list` still has the assay build from before the rename: uv tool uninstall assay"]
        out.append(Check("assay command", False,
                         f"{', '.join(found)}: still on `assay`, the name before the rename, a command benchbook does "
                         "not install", "\n      ".join(f"{n}. {s}" for n, s in enumerate(dict.fromkeys(steps), 1))))
    if unsure:
        out.append(Check("assay server", True,
                         f"{', '.join(unsure)}: `assay mcp` is benchbook's command from before the rename or another "
                         f"product's. If you set it up for benchbook, {EDIT_SERVER}; otherwise leave it"))
    return out


def _commands(hooks: Any) -> list[str]:
    """Every `command` in a settings file's hooks table."""
    if isinstance(hooks, dict):
        own = hooks.get("command")
        return [own] if isinstance(own, str) else [c for v in hooks.values() for c in _commands(v)]
    return [c for v in hooks for c in _commands(v)] if isinstance(hooks, list) else []


def _guarded(name: str, fn: Any, *args: Any) -> list[Check]:
    """A check that raises must not take the others (or --json) down with it."""
    try:
        res = fn(*args)
    except Exception as e:  # noqa: BLE001
        return [Check(name, False, f"check failed: {type(e).__name__}: {e}")]
    if res is None:
        return []
    return res if isinstance(res, list) else [res]


def claude_code_checks(root: Path) -> list[Check]:
    checks: list[Check] = []
    if claude_dir().is_dir():
        checks += _guarded("benchbook on PATH", check_path, root)
        checks += _guarded("claude code plugin", check_plugin, root)
        checks += _guarded("plugin hooks", check_plugin_hooks, root)
        checks += _guarded("hook cli", check_hook_cli)
        checks += _guarded("claude code env", check_env, root)
    else:
        checks.append(Check("claude code", True, f"{claude_dir()} not found; connection checks skipped"))
    checks += _guarded("assay command", check_assay_command, root)
    checks += _guarded("hook failures", check_hook_log, root.resolve())
    checks += _guarded("harness hook input", check_harness_input)  # every harness but Claude Code (docs/harnesses.md)
    return checks


# ---------------------------------------------------------------------- names from before the rename


def _legacy_config(start: Path | None) -> Check | None:
    cfg = config.load(start)
    if not cfg.legacy or cfg.path is None:
        return None
    old, new = config.LEGACY_CONFIG_DIR, config.CONFIG_DIR
    return Check("config folder", True,
                 f"{cfg.path} is in the folder from before the rename (still read in 0.1.x). To rename it, in "
                 f"{cfg.path.parent.parent}: git mv {old} {new}   (plain mv when the folder is not committed)")


def _legacy_data_dir() -> Check | None:
    from ..db.conn import data_dir, default_data_dirs

    if config.env_name("DATABASE_URL") or config.env_name("DATA_DIR"):
        return None  # the embedded default is not what this shell uses
    new, old = default_data_dirs()
    if data_dir() != old:
        return None
    return Check("data directory", True,
                 f"{old} is the embedded Postgres from before the rename; it stays in use and is never moved for you "
                 "(its database keeps the name assay). To move it, with no Claude Code session running: "
                 f"benchbook db stop && mkdir -p {shlex.quote(str(new.parent))} && "
                 f"mv {shlex.quote(str(old))} {shlex.quote(str(new))}")


def _legacy_state_dir() -> Check | None:
    new, old = config.default_state_dirs()
    if config.state_dir() != old:
        return None
    return Check("state directory", True,
                 f"{old} is the hook log and spool from before the rename; it stays in use. To move it, with no "
                 f"Claude Code session running: mv {shlex.quote(str(old))} {shlex.quote(str(new))}")


def _legacy_variables() -> Check | None:
    names = config.legacy_variables()
    if not names:
        return None
    return Check("legacy variables", True,
                 f"{', '.join(names)}: read under the name from before the rename when the {config.ENV_PREFIX}* one "
                 f"is unset; rename each to {config.ENV_PREFIX}<NAME> in your shell profile")


def legacy_checks(start: Path | None = None) -> list[Check]:
    """What this install still uses under the project's old name, assay. All of it keeps working during 0.1.x, so
    these lines pass; each says how to move to the new name. An install made after the rename gets none."""
    checks: list[Check] = []
    checks += _guarded("config folder", _legacy_config, start)
    checks += _guarded("data directory", _legacy_data_dir)
    checks += _guarded("state directory", _legacy_state_dir)
    checks += _guarded("legacy variables", _legacy_variables)
    return checks
