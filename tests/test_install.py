"""Install, uninstall and the plugin split (T07): the two plugins of the marketplace, the hook shim, the commands
install and uninstall run (against fake `claude` and `uv` programs), the Codex manifest merge, and the checks
`init` proposes per language."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from benchbook.checks import proposals
from benchbook.cli import doctor, install

ROOT = Path(__file__).resolve().parent.parent
UV = ["uv", "tool", "install", "--python", install.running_python()]
SHIM = ROOT / "integrations" / "claude-code" / "bin" / "benchbook-hook"


def fake(bin_dir: Path, name: str, log: Path) -> None:
    """A program that appends its argv to log and succeeds."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    p = bin_dir / name
    p.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\ncat >/dev/null 2>&1 || true\n')
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


# ------------------------------------------------------------------------------------------- the plugins

def test_the_marketplace_has_a_hook_plugin_and_an_mcp_plugin() -> None:
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    plugins = {p["name"]: ROOT / p["source"] for p in market["plugins"]}
    assert set(plugins) == {"benchbook", "benchbook-mcp"}
    hooks_only, mcp = plugins["benchbook"], plugins["benchbook-mcp"]
    for d, name in ((hooks_only, "benchbook"), (mcp, "benchbook-mcp")):
        assert json.loads((d / ".claude-plugin" / "plugin.json").read_text())["name"] == name
    assert not (hooks_only / ".mcp.json").exists() and not (hooks_only / "agents").exists()
    assert not (hooks_only / "skills").exists()
    assert (mcp / ".mcp.json").is_file() and (mcp / "agents" / "benchbook-worker.md").is_file()
    commands = [h["command"] for es in json.loads((hooks_only / "hooks" / "hooks.json").read_text())["hooks"].values()
                for e in es for h in e["hooks"]]
    assert commands and all(c.startswith('"${CLAUDE_PLUGIN_ROOT}/bin/benchbook-hook" ') for c in commands)
    assert set(doctor.CHECK_HOOKS) <= doctor._hook_commands(
        json.loads((hooks_only / "hooks" / "hooks.json").read_text())["hooks"])
    mode = git(ROOT, "ls-files", "-s", str(SHIM.relative_to(ROOT))).split()[0]
    assert mode == "100755"


def test_the_shim_runs_benchbook_or_notes_that_it_is_missing(tmp_path: Path) -> None:
    sh = ["sh", str(SHIM), "bash-result"]
    data = tmp_path / "data"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "CLAUDE_PLUGIN_DATA": str(data)}
    p = subprocess.run(sh, input="{}", env=env, capture_output=True, text=True)
    assert p.returncode == 0 and p.stdout == "" and p.stderr == ""
    assert "hook bash-result skipped" in (data / "missing-cli").read_text()
    log = tmp_path / "calls"
    fake(tmp_path / "bin", "assay", log)  # another package's command: it must not get the hook's input
    p = subprocess.run(sh, input="{}", env={**env, "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin"}, capture_output=True,
                       text=True)
    assert p.returncode == 0 and not log.exists()
    fake(tmp_path / "bin", "benchbook", log)
    p = subprocess.run(sh, input="{}", env={**env, "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin"},
                       capture_output=True, text=True)
    assert p.returncode == 0 and log.read_text().strip() == "benchbook hook bash-result"


# ------------------------------------------------------------------------------------------- install and uninstall

@pytest.fixture
def path_with_fakes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = tmp_path / "calls"
    for name in ("claude", "uv", "benchbook"):
        fake(tmp_path / "bin", name, log)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return log


def plugin_list(tmp_path: Path, text: str) -> None:
    p = tmp_path / "claude" / "plugins" / "installed_plugins.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_install_runs_uv_and_the_claude_plugin_commands(path_with_fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(install, "version", lambda: "0.1.0")
    plan = install.install()
    calls = path_with_fakes.read_text().splitlines()
    assert calls == [" ".join([*UV, "benchbook==0.1.0"]), "uv tool dir --bin",
                     "claude plugin marketplace add Jake-Network/benchbook",
                     "claude plugin install benchbook@benchbook"]
    assert any("benchbook init" in s for s in plan.done)
    install.install(mcp=True, cli=False)
    assert path_with_fakes.read_text().splitlines()[-1] == "claude plugin install benchbook-mcp@benchbook"


@pytest.mark.parametrize("on_path", [True, False])
def test_install_says_when_the_tool_folder_is_not_on_path(path_with_fakes: Path, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch, on_path: bool) -> None:
    """uvx benchbook install as a container's non-root user: uv's own warning stayed in the captured output, and the
    next shell had no benchbook."""
    tools = tmp_path / "home" / ".local" / "bin"
    uv = tmp_path / "bin" / "uv"
    uv.write_text(f'#!/bin/sh\n[ "$*" = "tool dir --bin" ] && echo "{tools}"\nexit 0\n')
    if on_path:
        monkeypatch.setenv("PATH", f"{tools}/:{os.environ['PATH']}")
    monkeypatch.setattr(install, "version", lambda: "0.1.0")
    notes = [s for s in install.install().done if "not on PATH" in s]
    assert notes == ([] if on_path else [f"note: benchbook is in {tools}, which is not on PATH: run uv tool "
                                         "update-shell, then open a new shell"])
    assert not [s for s in install.install(dry_run=True).done if "not on PATH" in s]


def git_source(commit: str) -> dict[str, object]:
    return {"url": "https://github.com/Jake-Network/benchbook", "vcs_info": {"vcs": "git", "commit_id": commit}}


def test_the_cli_is_installed_again_only_from_a_source_that_reproduces_it() -> None:
    cmd = install.cli_install_command
    # A release comes from PyPI, whatever it was installed from.
    assert cmd("0.1.0", None) == [*UV, "benchbook==0.1.0"]
    assert cmd("0.2.0rc1", git_source("a" * 40)) == [*UV, "benchbook==0.2.0rc1"]
    # Two development builds from different commits each reinstall their own commit, not the default branch.
    feature = cmd("0.2.dev1+gaaaaaaa", git_source("a" * 40))
    main = cmd("0.1.dev1+gbbbbbbb", git_source("b" * 40))
    assert feature == [*UV, "--from", f"git+https://github.com/Jake-Network/benchbook@{'a' * 40}", "benchbook"]
    assert main is not None and main[-2].endswith("@" + "b" * 40) and feature != main
    # A local directory, an editable checkout, a modified one or an unknown source has nothing to pin.
    for unknown in (None, {"url": "file:///home/me/benchbook", "dir_info": {"editable": True}},
                    {"url": "https://github.com/Jake-Network/benchbook", "vcs_info": {"vcs": "git"}}):
        assert cmd("0.1.dev3+gccccccc.d20261126", unknown) is None
    assert cmd("0.0.0+action", None) is None


def test_a_development_build_from_a_subdirectory_is_reinstalled_from_that_subdirectory() -> None:
    # One commit holds a benchbook at the root (0.3.dev1) and another under nested/ (0.2.dev1). The nested one is
    # reinstalled from nested/; dropping #subdirectory would replace it with the root's.
    commit = "c" * 40
    nested = {**git_source(commit), "subdirectory": "nested"}
    assert install.cli_install_command("0.2.dev1+gccccccc", nested) == [
        *UV, "--from", f"git+https://github.com/Jake-Network/benchbook@{commit}#subdirectory=nested", "benchbook"]
    assert install.cli_install_command("0.3.dev1+gccccccc", git_source(commit))[-2].endswith("@" + commit)  # type: ignore[index]
    # A source that cannot be written back as a uv requirement keeps the current CLI.
    for odd in ({**git_source(commit), "subdirectory": ["nested"]}, {**git_source(commit), "subdirectory": "a b"},
                {**git_source(commit), "url": "https://example.com/repo#frag"},
                {**git_source(commit), "vcs_info": {"vcs": "git", "commit_id": "main"}}):
        assert install.cli_install_command("0.2.dev1+gccccccc", odd) is None


@pytest.mark.parametrize(("v", "source"), [
    ("0.1.0", None),  # a release, from PyPI
    ("0.2.dev1+gaaaaaaa", git_source("a" * 40)),  # a development build, from its git commit
    ("0.2.dev1+gaaaaaaa", {**git_source("a" * 40), "subdirectory": "nested"}),  # and from its subdirectory
])
def test_every_reinstall_names_the_running_python(v: str, source: dict[str, object] | None) -> None:
    # uv may pick a free-threaded Python (cp314t) on its own, for which pixeltable-pgserver has no wheel: the CLI is
    # installed again under the interpreter running now, the one whose ABI is known to work.
    cmd = install.cli_install_command(v, source)
    assert cmd is not None and cmd[:5] == UV
    assert Path(cmd[4]).is_file() and cmd[4] == getattr(sys, "_base_executable", sys.executable)


def test_without_its_path_a_reinstall_still_names_the_variant(monkeypatch: pytest.MonkeyPatch) -> None:
    # Review of #34: a copied venv can outlive its base interpreter; then 3.14 alone could resolve to 3.14t.
    monkeypatch.setattr(sys, "_base_executable", "/gone/python3", raising=False)
    monkeypatch.setattr(sys, "executable", "/gone/python3")
    py = install.running_python()
    major_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert py in (f"{major_minor}+gil", f"{major_minor}t")


def test_a_printed_command_keeps_a_path_with_a_space_as_one_argument() -> None:
    # Review of #34: --dry-run and "run yourself" printed " ".join(argv), which a shell splits at the space.
    import shlex

    plan = install.Plan(dry_run=True)
    plan.run(["uv", "tool", "install", "--python", "/opt/my python/bin/python3", "benchbook==0.1.0"])
    shown = plan.done[-1].removeprefix("would run: ")
    assert shlex.split(shown)[4] == "/opt/my python/bin/python3"


def test_a_reinstall_names_the_interpreter_not_its_version(tmp_path: Path) -> None:
    # A GIL 3.14 and a free-threaded 3.14t both answer --python 3.14, and uv takes the first it finds; the path names
    # the one running. Its venv's interpreter is not it (the reinstall replaces that venv): the base one is.
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    out = subprocess.run([str(py), "-c", "from benchbook.cli.install import running_python as r; print(r())"],
                         capture_output=True, text=True, check=True,
                         env={**os.environ, "PYTHONPATH": str(ROOT / "src")}).stdout.strip()
    assert Path(out).is_file() and not Path(out).is_relative_to(venv)
    assert Path(out).resolve() == Path(getattr(sys, "_base_executable", sys.executable)).resolve()


def test_a_build_without_a_source_keeps_the_current_cli(path_with_fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(install, "version", lambda: "0.1.dev3+gccccccc.d20261126")
    monkeypatch.setattr(install, "install_source", lambda: None)
    plan = install.install()
    assert not [c for c in path_with_fakes.read_text().splitlines() if c.startswith("uv ")]
    assert any("kept the current benchbook CLI" in s and "--no-cli" in s for s in plan.done)


def test_no_cli_runs_no_uv(path_with_fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(install, "version", lambda: "0.1.0")
    plan = install.install(cli=False)
    assert not [c for c in path_with_fakes.read_text().splitlines() if c.startswith("uv ")]
    assert not any("kept the current" in s for s in plan.done)


def test_without_claude_every_plugin_command_is_printed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    plan = install.install(mcp=True, cli=False)
    # in a clean container the first command came alone and then again with the others
    [line] = [s for s in plan.done if s.startswith("run yourself")]
    assert line == ("run yourself (claude not found): claude plugin marketplace add Jake-Network/benchbook && claude "
                    "plugin install benchbook@benchbook && claude plugin install benchbook-mcp@benchbook")


def test_a_failed_marketplace_add_names_every_plugin_command(path_with_fakes: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """/code-review of PR #67: offline, install said only that the marketplace add failed."""
    from benchbook.errors import BenchbookError

    bin_claude = path_with_fakes.parent / "bin" / "claude"
    bin_claude.write_text("#!/bin/sh\necho offline >&2\nexit 1\n")
    with pytest.raises(BenchbookError, match="run yourself: claude plugin marketplace add .* && claude plugin "
                                             "install benchbook@benchbook"):
        install.install(cli=False)


def test_the_hook_cli_check_asks_for_an_install_only_when_benchbook_is_missing(
        path_with_fakes: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.config import state_dir

    record = state_dir() / doctor.MISSING_CLI
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("2026-11-26T00:00:00Z benchbook is not on PATH; hook bash-result skipped\n")
    found = doctor.check_hook_cli()  # the fixture's fake benchbook is on PATH again
    assert found is not None and not found.ok and "on this shell's PATH now" in found.detail
    assert found.fix is not None and "uv tool install" not in found.fix and str(record) in found.fix
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    missing = doctor.check_hook_cli()
    assert missing is not None and missing.fix is not None
    assert "uv tool install --python 3.13 benchbook" in missing.fix
    record.unlink()
    assert doctor.check_hook_cli() is None


def test_dry_run_runs_nothing(path_with_fakes: Path) -> None:
    plan = install.install(dry_run=True)
    assert not path_with_fakes.exists()
    assert "would run: claude plugin install benchbook@benchbook" in plan.done


def test_codex_manifest_is_merged_and_stripped(path_with_fakes: Path, tmp_path: Path) -> None:
    target = tmp_path / "codex" / "hooks.json"
    target.parent.mkdir()
    mine = {"type": "command", "command": "my-linter"}
    target.write_text(json.dumps({"hooks": {"PostToolUse": [{"matcher": "^Bash$", "hooks": [mine]}]}}))
    install.install("codex", cli=False)
    install.install("codex", cli=False)  # twice: still one benchbook entry per event
    merged = json.loads(target.read_text())["hooks"]
    assert [h["command"] for e in merged["PostToolUse"] for h in e["hooks"]] == [
        "my-linter", "benchbook hook bash-result --harness codex", "benchbook hook notes --harness codex"]
    assert len(merged["SubagentStop"]) == 1
    install.uninstall(None)
    assert json.loads(target.read_text())["hooks"] == {"PostToolUse": [{"matcher": "^Bash$", "hooks": [mine]}]}


def test_gemini_install_preserves_other_settings_and_grouped_hooks(path_with_fakes: Path, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "gemini"))
    target = tmp_path / "gemini" / ".gemini" / "settings.json"
    target.parent.mkdir(parents=True)
    mine = {"type": "command", "command": "my-linter"}
    ours = {"type": "command", "command": "benchbook hook notes --harness gemini"}
    group = {"matcher": "read_file", "sequential": True, "hooks": [mine]}
    existing = {"general": {"vimMode": True}, "hooks": {"AfterTool": [group]}}
    target.write_text(json.dumps({**existing, "hooks": {"AfterTool": [{**group, "hooks": [mine, ours]}]}}))

    install.install("gemini", cli=False)
    merged = json.loads(target.read_text())
    install.install("gemini", cli=False)
    assert json.loads(target.read_text()) == merged
    assert merged["general"] == existing["general"]
    assert merged["hooks"]["AfterTool"][0] == group
    assert set(merged["hooks"]) == {"AfterTool", "SessionStart"}

    install.uninstall(None)
    assert json.loads(target.read_text()) == existing


def test_uninstall_removes_plugins_state_and_the_local_folder(path_with_fakes: Path, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / ".benchbook").mkdir()
    (repo / ".benchbook" / "config.toml").write_text('project = "x"\n')
    (repo / ".git" / "info" / "exclude").write_text("*.log\n/.benchbook/\n")
    plugin_list(tmp_path, json.dumps({"plugins": {"benchbook@benchbook": [{"scope": "user", "installPath": "/x"}]}}))
    state = tmp_path / "state" / "benchbook"
    (state / "spool").mkdir(parents=True)
    plan = install.uninstall(repo, dry_run=True)
    assert state.exists() and (repo / ".benchbook").exists() and any("would remove" in s for s in plan.done)
    plan = install.uninstall(repo)
    assert not state.exists() and not (repo / ".benchbook").exists()
    assert (repo / ".git" / "info" / "exclude").read_text() == "*.log\n"
    calls = path_with_fakes.read_text().splitlines()
    assert "claude plugin uninstall benchbook@benchbook --scope user" in calls
    assert any("kept the embedded database" in s for s in plan.done)


HERE, GONE = "HERE", "/gone/checkout"  # HERE: replaced by the checkout uninstall runs in
SUB = "HERE/sub"  # Claude Code records the folder the install was made in
USER = {"scope": "user", "installPath": "/x"}


@pytest.mark.parametrize(("plugins", "ran", "said"), [
    (None, [], "no benchbook plugin is installed"),  # no list: Claude Code never installed a plugin
    ({"other@market": [USER]}, [], "no benchbook plugin is installed"),
    ({"benchbook@benchbook": [USER]}, ["benchbook@benchbook --scope user"], None),
    ({"benchbook@benchbook": {"installPath": "/x"}, "assay@assay": [USER]},  # an entry from before scopes
     ["benchbook@benchbook", "assay@assay --scope user"], None),
    ({"benchbook-mcp@benchbook": [{"scope": "local", "projectPath": HERE}]},
     ["benchbook-mcp@benchbook --scope local"], None),
    ({"benchbook@benchbook": [{"scope": "local", "projectPath": SUB}]}, ["benchbook@benchbook --scope local"], None),
    # a deleted worktree inside this checkout is another checkout
    ({"benchbook@benchbook": [{"scope": "local", "projectPath": "HERE/gone"}]}, [], "kept benchbook@benchbook"),
    ({"benchbook@benchbook": [{"scope": "local", "projectPath": GONE}]}, [],
     f"mkdir -p {GONE} && cd {GONE} && git init -q && claude plugin uninstall benchbook@benchbook --scope local"),
    # .claude/settings.json is the repository's, shared with everyone who clones it
    ({"benchbook@benchbook": [{"scope": "project", "projectPath": HERE}]}, [], "--scope project"),
    ({"benchbook@benchbook": [{"scope": "project"}]}, [], "in the project scope; to remove it: claude"),
    ("not JSON", ["benchbook@benchbook", "benchbook-mcp@benchbook", "assay@assay"],  # unknown: try them all
     "cannot be read"),
])
def test_uninstall_removes_the_installed_plugins_only(path_with_fakes: Path, tmp_path: Path, plugins: object,
                                                      ran: list[str], said: str | None) -> None:
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    git(repo, "init", "-q")
    if plugins is not None:
        plugin_list(tmp_path, plugins if isinstance(plugins, str) else
                    json.dumps({"version": 2, "plugins": plugins}).replace(HERE, str(repo)))
    commands = [f"claude plugin uninstall {x}" for x in ran]
    shown = [f"cd {repo}{'/sub' if SUB in json.dumps(plugins) else ''} && {c}" if "local" in c else c for c in commands]
    plan = install.uninstall(repo, dry_run=True)
    assert [s.removeprefix("would run: ") for s in plan.done if "would run: " in s and "claude" in s] == shown
    plan = install.uninstall(repo)
    calls = path_with_fakes.read_text().splitlines() if path_with_fakes.exists() else []
    assert [c for c in calls if c.startswith("claude")] == commands
    assert not any("failed" in s for s in plan.done)
    assert said is None or any(said in s for s in plan.done)


@pytest.mark.parametrize("scope", ["local", "project"])
def test_removing_a_deleted_worktrees_install_leaves_the_checkout_around_it(
        path_with_fakes: Path, tmp_path: Path, scope: str) -> None:
    """Claude Code 2.1.335 edits the settings of the git checkout it finds from the folder it runs in: the printed
    command, run in a recreated .claude/worktrees folder, turned the plugin off in the main checkout."""
    repo = tmp_path / "my repo"
    repo.mkdir()
    git(repo, "init", "-q")
    gone = repo / ".claude" / "worktrees" / "w"
    plugin_list(tmp_path, json.dumps({"plugins": {"benchbook@benchbook": [
        {"scope": scope, "projectPath": str(gone)}]}}))
    kept = next(s for s in install.uninstall(repo).done if s.startswith("kept benchbook@benchbook"))
    command = kept.split("then delete the folder again: ")[1]  # to the end of the line, as it is pasted
    (tmp_path / "bin" / "claude").write_text(
        f'#!/bin/sh\necho "$*" > "{tmp_path}/args"\ngit rev-parse --show-toplevel > "{tmp_path}/edited"\n')
    subprocess.run(["sh", "-c", command], check=True, cwd=tmp_path)
    assert (tmp_path / "args").read_text().strip() == f"plugin uninstall benchbook@benchbook --scope {scope}"
    assert (tmp_path / "edited").read_text().strip() == str(gone)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_an_install_made_in_an_unreadable_folder_is_another_checkouts(path_with_fakes: Path, tmp_path: Path) -> None:
    repo, private = tmp_path / "repo", tmp_path / "private"
    private.mkdir()
    repo.mkdir()
    git(repo, "init", "-q")
    plugin_list(tmp_path, json.dumps({"plugins": {"benchbook@benchbook": [
        {"scope": "local", "projectPath": str(private / "x")}]}}))
    private.chmod(0)
    try:
        plan = install.uninstall(repo, dry_run=True)
    finally:
        private.chmod(0o700)
    kept = next(s for s in plan.done if s.startswith("kept benchbook@benchbook"))
    assert "gone" not in kept and "delete" not in kept and "mkdir" not in kept  # it may well be there


def test_uninstall_in_a_linked_worktree_says_that_the_main_one_is_off_too(path_with_fakes: Path,
                                                                          tmp_path: Path) -> None:
    """Both worktrees' local scope is the main worktree's settings.local.json (Claude Code 2.1.335)."""
    main, linked, other = tmp_path / "main", tmp_path / "linked", tmp_path / "other"
    for repo in (main, other):
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
    git(main, "worktree", "add", "-q", str(linked))
    plugin_list(tmp_path, json.dumps({"plugins": {
        "benchbook@benchbook": [{"scope": "local", "projectPath": str(p)} for p in (main, linked, other)],
        "benchbook-mcp@benchbook": [{"scope": "local", "projectPath": str(main)}]}}))
    kept = [s for s in install.uninstall(linked).done if s.startswith("kept benchbook")]
    assert [("now turned off there too" in s, s.split("to remove it: ")[1].split(" &&")[0]) for s in kept] == [
        (True, f"cd {main}"), (False, f"cd {other}"), (False, f"cd {main}")]  # the last one was not installed in linked


def test_uninstall_keeps_the_folder_when_git_does_not_answer(path_with_fakes: Path, tmp_path: Path) -> None:
    """A corrupt index makes git ls-files fail with no output; that is no answer, not "untracked"."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / ".benchbook").mkdir()
    (repo / ".benchbook" / "config.toml").write_text('project = "x"\n')
    git(repo, "add", ".benchbook")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "tracked")
    (repo / ".git" / "index").write_bytes(b"not an index")
    for dry in (True, False):
        plan = install.uninstall(repo, dry_run=dry)
        assert (repo / ".benchbook" / "config.toml").exists()
        assert not any("benchbook folder" in s for s in plan.done)
        assert any(s.startswith(f"kept {repo / '.benchbook'}: git ls-files failed") for s in plan.done)
    plain = tmp_path / "plain"  # outside any repository (cli's _repo_root falls back to the cwd)
    (plain / ".benchbook").mkdir(parents=True)
    plan = install.uninstall(plain)
    assert (plain / ".benchbook").is_dir() and any("git ls-files failed" in s for s in plan.done)


@pytest.mark.parametrize("version_marker", [False, True])
def test_purge_keeps_a_directory_that_is_not_a_cluster(path_with_fakes: Path, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       version_marker: bool) -> None:
    data = tmp_path / "data"
    (data / "keep.txt").parent.mkdir()
    (data / "keep.txt").write_text("mine\n")
    if version_marker:
        (data / "PG_VERSION").write_text("16\n")
    monkeypatch.setenv("BENCHBOOK_DATA_DIR", str(data))
    for dry in (True, False):
        plan = install.uninstall(None, dry_run=dry, purge=True)
        assert (data / "keep.txt").read_text() == "mine\n"
        assert any("not a PostgreSQL data directory" in s for s in plan.done)
        assert not any("the embedded database:" in s for s in plan.done)


def test_purge_removes_a_cluster_only_after_its_server_is_confirmed_stopped(
        path_with_fakes: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.db import conn
    from benchbook.errors import BenchbookError

    data = tmp_path / "pg"
    (data / "base").mkdir(parents=True)
    (data / "global").mkdir()
    (data / "PG_VERSION").write_text("16\n")
    (data / "global" / "pg_control").touch()
    monkeypatch.setenv("BENCHBOOK_DATA_DIR", str(data))
    plan = install.uninstall(None, dry_run=True, purge=True)
    assert data.is_dir() and f"would remove the embedded database: {data}" in plan.done

    def still_running(d: Path | None = None) -> bool:
        raise BenchbookError("not confirmed stopped")

    monkeypatch.setattr(conn, "stop_embedded", still_running)
    plan = install.uninstall(None, purge=True)
    assert (data / "PG_VERSION").is_file()
    assert any(s.startswith(f"kept the embedded database {data}") for s in plan.done)

    monkeypatch.setattr(conn, "stop_embedded", lambda d=None: False)
    plan = install.uninstall(None, purge=True)
    assert data.is_dir() and any("could not be confirmed" in s for s in plan.done)

    stopped: list[Path | None] = []
    monkeypatch.setattr(conn, "stop_embedded", lambda d=None: stopped.append(d) or True)
    plan = install.uninstall(None, purge=True)
    assert stopped == [data] and not data.exists()
    assert f"removed the embedded database: {data}" in plan.done


# ------------------------------------------------------------------------------------------- init's proposals

@pytest.mark.parametrize(("files", "want"), [
    ({"pyproject.toml": "[project]\nname = 'x'\n[dependency-groups]\ndev = ['pytest', 'ruff']\n", "uv.lock": ""},
     {"unit": "uv run pytest -q --junitxml={junit}", "lint": "uv run ruff check"}),
    ({"pyproject.toml": "[project]\nname = 'x'\n", "tests/test_a.py": ""},
     {"unit": "python -m pytest -q --junitxml={junit}"}),
    ({"package.json": json.dumps({"scripts": {"test": "vitest run", "lint": "eslint ."}}), "pnpm-lock.yaml": ""},
     {"unit": "pnpm test", "lint": "pnpm run lint"}),
    ({"package.json": json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}})}, {}),
    ({"go.mod": "module x\n"}, {"unit": "go test ./...", "lint": "go vet ./..."}),
    ({"Cargo.toml": "[package]\nname = 'x'\n"}, {"unit": "cargo test"}),
    # a Makefile target is proposed as it is: what it runs also depends on prerequisites, variables and includes
    ({"Makefile": "test:\n\tpytest\nlint:\n\truff check\n"}, {"unit": "make test", "lint": "make lint"}),
    ({"Makefile": ".PHONY: test\ntest: build ## run the tests\n\tpytest\n", "pyproject.toml": "[tool.pytest]\n"},
     {"unit": "make test"}),
    ({"Makefile": "test := 1\n"}, {}),
    ({"Makefile": "test ::= 1\n"}, {}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\npython_files = ['check_*.py']\n"},
     {"unit": "python -m pytest -q --junitxml={junit}"}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\naddopts = '--doctest-modules'\n"},
     {"unit": "python -m pytest -q --junitxml={junit}"}),
    ({"pyproject.toml": "[project]\nname = 'x'\n[project.optional-dependencies]\ntest = ['pytest-doctestplus']\n"
                        "[tool.pytest.ini_options]\ntestpaths = ['tests']\ndoctest_optionflags = 'ELLIPSIS'\n"}, {}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\n"}, {}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\n", "tox.ini": "[pytest]\n"}, {}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\n", "pkg/test_a.py": ""},  # pytest finds it
     {"unit": "python -m pytest -q --junitxml={junit}"}),
    ({"pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['.']\n"},
     {"unit": "python -m pytest -q --junitxml={junit}"}),
    ({"package.json": json.dumps({"scripts": {"test": "vitest run"}}), "bun.lock": "{}"}, {"unit": "bun run test"}),
    ({"Makefile": "test:\n\tpytest\n", "pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\n"},
     {"unit": "make test"}),
    # ruff: where uv run finds it, else uvx with the version the project names
    ({"pyproject.toml": "[dependency-groups]\nlint = ['ruff>=0.5,<0.6']\ndev = [{include-group = 'lint'}]\n",
      "uv.lock": ""}, {"lint": "uv run ruff check"}),
    ({"pyproject.toml": "[project]\nname = 'x'\n[project.optional-dependencies]\nlint = ['ruff == 0.6.9']\n",
      "uv.lock": ""}, {"lint": "uvx ruff@0.6.9 check"}),
    ({"pyproject.toml": "[dependency-groups]\nlint = ['ruff>=0.5,<0.6']\n", "uv.lock": ""},
     {"lint": "uvx --from 'ruff>=0.5,<0.6' ruff check"}),
    ({"pyproject.toml": "[tool.ruff]\nline-length = 100\n[dependency-groups]\ndev = ['ruff-lsp']\n", "uv.lock": ""},
     {"lint": "uvx ruff check"}),
    # uv installs tool.uv.dev-dependencies with the dev group: only when dev is a default group, not by include-group
    ({"pyproject.toml": "[tool.uv]\ndev-dependencies = ['ruff==0.6.9']\n", "uv.lock": ""},
     {"lint": "uv run ruff check"}),
    ({"pyproject.toml": "[tool.uv]\ndefault-groups = 'all'\ndev-dependencies = ['ruff==0.6.9']\n", "uv.lock": ""},
     {"lint": "uv run ruff check"}),
    ({"pyproject.toml": "[tool.uv]\ndefault-groups = []\ndev-dependencies = ['ruff==0.6.9']\n", "uv.lock": ""},
     {"lint": "uvx ruff@0.6.9 check"}),
    ({"pyproject.toml": "[dependency-groups]\ndev = ['iniconfig']\nlint = [{include-group = 'dev'}]\n[tool.uv]\n"
                        "default-groups = ['lint']\ndev-dependencies = ['ruff==0.6.9']\n", "uv.lock": ""},
     {"lint": "uvx ruff@0.6.9 check"}),
    # and it compares group names normalized
    ({"pyproject.toml": "[dependency-groups]\nLint_Tools = ['ruff==0.6.9']\ndev = [{include-group = 'lint.tools'}]\n",
      "uv.lock": ""}, {"lint": "uv run ruff check"}),
    ({"package.json": json.dumps({"scripts": {"typecheck": "tsc --noEmit"}})}, {"lint": "npm run typecheck"}),
    ({"package.json": json.dumps({"scripts": {"lint": "eslint .", "typecheck": "tsc"}}),
      "Makefile": "lint:\n\tnpm run lint\n"}, {"lint": "make lint", "typecheck": "npm run typecheck"}),
])
def test_init_proposes_the_repositorys_own_checks(tmp_path: Path, files: dict[str, str],
                                                  want: dict[str, str]) -> None:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    prop = proposals.propose(tmp_path)
    assert prop.checks == want
    if want:
        import tomllib

        from benchbook.config import parse_checks, parse_guard

        table = tomllib.loads(prop.toml())
        assert set(parse_checks(table["checks"])) == set(want)
        assert ".benchbook/config.toml" in parse_guard(table["guard"])[0]


FIELD = {
    # a uv workspace whose test packages have the same names: the Makefile runs them apart
    "workspace": ({"pyproject.toml": "[tool.uv.workspace]\nmembers = ['packages/*']\n[dependency-groups]\n"
                                     "dev = ['pytest', 'ruff']\n", "uv.lock": "",
                   "Makefile": "# the tests packages collide, so one run cannot collect them\ntest:\n\tuv run pytest "
                               "packages/a/tests\n\tuv run pytest packages/b/tests\n\tuv run pytest tests\n\n"
                               "lint:\n\tuv run ruff check .\n\tuv run ruff format --check .\n"},
                  {"checks": {"unit": {"cmd": "make test"}, "lint": {"cmd": "make lint"}},
                   "guard": ["Makefile", "**/tests/**", "**/conftest.py", "**/test_*.py", "**/*_test.py",
                             ".benchbook/config.toml"]}),
    # a release tree without its tests, with ruff pinned outside what uv run installs
    "release tree": ({"pyproject.toml": "[project]\nname = 'x'\n[tool.pytest.ini_options]\ntestpaths = ['tests']\n"
                                        "[tool.ruff]\nrequired-version = '==0.6.9'\n", "uv.lock": ""},
                     {"checks": {"lint": {"cmd": "uvx ruff@0.6.9 check"}}, "guard": [".benchbook/config.toml"]}),
    "next.js": ({"package.json": json.dumps({"scripts": {"test": "vitest run", "lint": "eslint .",
                                                         "typecheck": "tsc --noEmit"},
                                             "dependencies": {"next": "16.0.0"}}),
                 "package-lock.json": "{}", "tests/setup.ts": "", "e2e/login.spec.ts": "", "vitest.config.ts": "",
                 "playwright.config.ts": "", "next-env.d.ts": "", ".gitignore": "next-env.d.ts\n"},
                {"checks": {"unit": {"cmd": "npm test"}, "lint": {"cmd": "npm run lint && npm run typecheck"}},
                 "guard": ["**/*.test.*", "**/*.spec.*", "**/__tests__/**", "tests/**", "e2e/**",
                           "playwright.config.ts", "vitest.config.ts", ".benchbook/config.toml"],
                 "verify": {"prepare": "npm ci"}}),
}


@pytest.mark.parametrize("shape", FIELD)
def test_init_writes_the_config_three_field_repositories_needed(tmp_path: Path, db_url: str, shape: str) -> None:
    """Each needed its first proposal corrected by hand; these are the configs that worked."""
    import tomllib
    import uuid

    files, want = FIELD[shape]
    for name, text in files.items():  # type: ignore[attr-defined]
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    p = subprocess.run([sys.executable, "-m", "benchbook.cli", "init", "--yes", "--project",
                        f"t-{uuid.uuid4().hex[:10]}"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "XDG_STATE_HOME": str(tmp_path / "state")})
    assert p.returncode == 0, p.stderr
    cfg = tomllib.loads((tmp_path / ".benchbook" / "config.toml").read_text())
    assert {"checks": cfg["checks"], "guard": cfg["guard"]["paths"],
            **({"verify": cfg["verify"]} if "verify" in cfg else {})} == want
    assert ("no unit check proposed: pytest's testpaths" in p.stdout) is (shape == "release tree")
    assert ("the type check needs next-env.d.ts" in p.stdout) is (shape == "next.js")


@pytest.mark.parametrize(("files", "prepare"), [
    ({"package-lock.json": "{}"}, "npm ci"),
    ({"pnpm-lock.yaml": ""}, "pnpm install --frozen-lockfile"),
    ({"yarn.lock": "__metadata:\n  version: 8\n"}, "yarn install --immutable"),
    ({"yarn.lock": "# yarn lockfile v1\n"}, "yarn install --frozen-lockfile"),
    ({"bun.lock": "{}"}, "bun install --frozen-lockfile"),
    ({}, None),  # nothing says which versions
    ({"package-lock.json": "{}", "Makefile": "test:\n\tnpm test\n"}, "npm ci"),
    ({"package-lock.json": "{}", "pyproject.toml": "[project]\n[dependency-groups]\ndev = ['pytest', 'ruff']\n"}, None),
    ({"package-lock.json": "{}", "pyproject.toml": "[project]\n[dependency-groups]\ndev = ['pytest', 'ruff']\n",
      "Makefile": "test: py js\npy:\n\tpytest\njs:\n\tnpm test\nlint:\n\truff check\n"}, "npm ci"),
    ({"package-lock.json": "{}", ".gitignore": "package-lock.json\n"}, None),  # a clean worktree has no lockfile
])
def test_init_proposes_the_install_a_clean_worktree_needs(tmp_path: Path, files: dict[str, str],
                                                         prepare: str | None) -> None:
    for name, text in {"package.json": json.dumps({"scripts": {"test": "vitest run"}}), **files}.items():
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    assert proposals.propose(tmp_path).prepare == prepare


@pytest.mark.parametrize("pyproject", ["[tool.pytest.ini_options]\ntestpaths = ['old']\n", "[project]\nname = 'x'\n"])
@pytest.mark.parametrize(("name", "text"), [
    ("pytest.toml", "[pytest]\npython_files = ['check_*.py']\n"),
    (".pytest.toml", "[pytest]\npython_files = ['check_*.py']\n"),
    ("pytest.ini", "[pytest]\npython_files = check_*.py\n"), (".pytest.ini", "[pytest]\npython_files = check_*.py\n"),
])
def test_a_pytest_config_of_its_own_comes_before_pyproject(tmp_path: Path, name: str, text: str,
                                                           pyproject: str) -> None:
    """pytest collects check_a.py here: it reads none of pyproject.toml's options, so its old testpaths say nothing."""
    (tmp_path / "pyproject.toml").write_text(pyproject)
    (tmp_path / name).write_text(text)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "check_a.py").write_text("def test_a(): pass\n")
    git(tmp_path, "init", "-q", "-b", "main")
    prop = proposals.propose(tmp_path)
    assert (prop.checks, prop.notes) == ({"unit": "python -m pytest -q --junitxml={junit}"}, [])


def test_a_tracked_lockfile_comes_before_an_untracked_one(tmp_path: Path) -> None:
    """A local pnpm-lock.yaml beside the tracked package-lock.json: init proposed pnpm test, and no install."""
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run", "lint": "eslint ."}}))
    (tmp_path / "package-lock.json").write_text("{}")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    (tmp_path / "pnpm-lock.yaml").write_text("")
    prop = proposals.propose(tmp_path)
    assert (prop.checks, prop.prepare) == ({"unit": "npm test", "lint": "npm run lint"}, "npm ci")


def test_a_lockfile_without_a_package_json_installs_nothing(tmp_path: Path) -> None:
    """npm ci fails without a package.json, and then no check runs."""
    (tmp_path / "Makefile").write_text("test:\n\tgo test ./...\n")
    (tmp_path / "go.mod").write_text("module x\n")
    (tmp_path / "package-lock.json").write_text("{}")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    prop = proposals.propose(tmp_path)
    assert (prop.checks, prop.prepare) == ({"unit": "make test", "lint": "go vet ./..."}, None)


def next_repo(root: Path, scripts: dict[str, str], files: dict[str, str]) -> proposals.Proposal:
    package = {"scripts": scripts, "dependencies": {"next": "16.0.0"}, "devDependencies": {"tsc-alias": "1.8.0"}}
    for name, text in {"package.json": json.dumps(package), "package-lock.json": "{}",
                       ".gitignore": "next-env.d.ts\n", **files}.items():
        (root / name).write_text(text)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    return proposals.propose(root)


def test_next_env_is_neither_copied_nor_generated_by_the_proposal(tmp_path: Path) -> None:
    """A [verify] copy of it, proposed where Next.js had run, failed in a new clone before any check ran. next typegen
    in prepare rewrote tsconfig.json and installed missing packages, so a commit broken there passed."""
    clone = next_repo(tmp_path, {"typecheck": "tsc"}, {})
    (tmp_path / "next-env.d.ts").write_text("")
    assert proposals.propose(tmp_path) == clone
    assert clone.prepare == "npm ci"
    assert "copy" not in clone.toml()
    note, = clone.notes
    assert 'prepare = "npm ci && CI=1 npx next typegen && git checkout -q -- tsconfig.json"' in note
    assert "next.config" in note


@pytest.mark.parametrize(("scripts", "files", "noted"), [
    ({"typecheck": "tsgo --noEmit"}, {}, True),
    ({"lint": "eslint . && tsc --noEmit"}, {}, True),
    ({"lint": "eslint ."}, {"Makefile": "test:\n\tnpx tsc --noEmit\n"}, True),
    ({"test": "vitest run", "build:lib": "tsc -p lib"}, {}, False),  # no check runs that script
    ({"test": "vitest run"}, {"Makefile": "types:\n\tnpx tsc\n"}, False),  # nor that Makefile
    ({"typecheck": "next typegen && tsc"}, {}, False),
    ({"typecheck": "tsc"}, {".gitignore": "", "next-env.d.ts": ""}, False),  # tracked: the worktree has it
])
def test_the_next_env_note_follows_what_the_proposed_checks_run(tmp_path: Path, scripts: dict[str, str],
                                                                files: dict[str, str], noted: bool) -> None:
    prop = next_repo(tmp_path, scripts, files)
    assert [("next-env.d.ts" in n) for n in prop.notes] == ([True] if noted else [])
    assert prop.prepare == "npm ci"


def test_a_proposal_leaves_out_tables_the_config_has(tmp_path: Path) -> None:
    """TOML takes no table twice: init appended a second [guard] and no later command could read config.toml."""
    import tomllib

    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
    (tmp_path / "package-lock.json").write_text("{}")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    config = '[guard]\npaths = ["x/**"]\n\n[verify]\ncopy = [".env"]\n\n'
    text = proposals.propose(tmp_path).toml(present=tomllib.loads(config))
    assert tomllib.loads(config + text) == {"guard": {"paths": ["x/**"]}, "verify": {"copy": [".env"]},
                                            "checks": {"unit": {"cmd": "npm test"}}}


PYTEST = {"unit": "python -m pytest -q --junitxml={junit}"}


@pytest.mark.parametrize(("files", "want", "source"), [
    ({"requirements.txt": "pytest\n", "tests/test_a.py": ""}, PYTEST, "requirements.txt"),
    ({"setup.py": "from setuptools import setup\nsetup()\n", "tests/test_a.py": ""}, PYTEST, "setup.py"),
    # the review's cases (2026-12-07): pytest would collect nothing and exit 5 on every commit
    ({"setup.py": "from setuptools import setup\nsetup()\n", "tests/conftest.py": ""}, {}, None),
    ({"requirements.txt": "", "tests/a.spec.js": ""}, {}, None),
    ({"requirements.txt": "", "scripts/latest_release.py": "", "tools/run_test_suite.py": ""}, {}, None),
    ({"pytest.ini": "[pytest]\npython_files = check_*.py\n", "tests/check_a.py": ""}, PYTEST, "pytest.ini"),
    ({"setup.cfg": "[metadata]\nname = x\n", "src/pkg/test_a.py": ""}, PYTEST, "setup.cfg"),
    ({"pkg/tests/test_a.py": ""}, PYTEST, "pkg/tests/"),  # test files alone: their folder
    # the review's cases (PR #67): git quotes a non-ASCII path, and a config names other files and folders
    ({"tests/한글/test_smoke.py": ""}, PYTEST, "tests/한글/"),
    ({"requirements.txt": "", "tests/한글/test_smoke.py": ""}, PYTEST, "requirements.txt"),
    ({"pytest.ini": "[pytest]\ntestpaths = qa\npython_files = spec_*.py\n", "qa/spec_smoke.py": ""}, PYTEST,
     "pytest.ini"),
    ({"tox.ini": "[pytest]\npython_files = spec_*.py\n", "qa/spec_smoke.py": ""}, PYTEST, "tox.ini"),
    ({"setup.cfg": "[tool:pytest]\npython_files = spec_*.py check_*.py\n", "qa/check_a.py": ""}, PYTEST,
     "setup.cfg"),
    ({"pytest.toml": "[pytest]\npython_files = ['spec_*.py']\n", "qa/spec_smoke.py": ""}, PYTEST, "pytest.toml"),
    # pytest collects neither: a test file outside testpaths, or one python_files does not name
    ({"pytest.ini": "[pytest]\ntestpaths = qa\n", "qa/helpers.py": "", "tools/test_gen.py": ""}, {}, None),
    ({"requirements.txt": "", "setup.cfg": "[tool:pytest]\npython_files = spec_*.py\n", "pkg/test_a.py": ""}, {},
     None),
    # the third review's case (PR #67): testpaths has no test, and pytest does not look in tests/ outside it
    ({"pytest.ini": "[pytest]\ntestpaths = qa\n", "qa/README": "", "tests/test_a.py": ""}, {}, None),
    ({"test_a.py": ""}, PYTEST, "test_a.py"),
    ({"requirements.txt": "", "pyproject.toml": "", "tests/test_a.py": ""}, PYTEST, "requirements.txt"),
    ({"requirements.txt": "requests\n"}, {}, None),  # no tests
    ({"requirements.txt": "", "pyproject.toml": "[tool", "tests/test_a.py": ""}, {}, None),  # pytest stops on it
    # the other languages' files say more about how the tests run
    ({"package.json": json.dumps({"scripts": {"test": "vitest run"}}), "tools/test_gen.py": ""},
     {"unit": "npm test"}, "package.json"),
    ({"Makefile": "test:\n\t./run-tests\n", "requirements.txt": "", "tests/test_a.py": ""},
     {"unit": "make test"}, "Makefile"),
])
def test_python_tests_without_a_pyproject_get_pytest(tmp_path: Path, files: dict[str, str], want: dict[str, str],
                                                     source: str | None) -> None:
    """A repository with requirements.txt or setup.py and a tests folder got no check from init."""
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    prop = proposals.propose(tmp_path)
    assert (prop.checks, prop.found_in) == (want, [source] if source else [])
    assert ("**/tests/**" in prop.guard_paths) is (want == PYTEST)


def test_the_guard_covers_what_pytest_collects_by_default_and_its_testpaths(tmp_path: Path) -> None:
    """The third review of PR #67: pytest collects qa/math_test.py (*_test.py is a default pattern), and the guard
    left it out."""
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = qa\n")
    (tmp_path / "qa").mkdir()
    (tmp_path / "qa" / "math_test.py").write_text("")
    git(tmp_path, "init", "-q", "-b", "main")
    prop = proposals.propose(tmp_path)
    assert prop.checks == PYTEST and {"**/*_test.py", "qa/**"} <= set(prop.guard_paths)


@pytest.mark.parametrize(("files", "want"), [
    # the review of PR #67: a pattern with a folder, and helpers beside the tests of a wildcard testpaths
    ({"pytest.ini": "[pytest]\npython_files = qa/spec_*.py\n", "qa/spec_a.py": ""}, ["**/qa/spec_*.py"]),
    ({"pytest.ini": "[pytest]\ntestpaths = packages/*/checks\n", "packages/a/checks/test_a.py": ""},
     ["packages/*/checks/**"]),
    ({"pytest.ini": "[pytest]\ntestpaths = qa/check.py\n", "qa/check.py": ""}, ["qa/check.py"]),
    ({"pytest.ini": '[pytest]\ntestpaths = "my tests" ./qa/\n', "my tests/test_a.py": ""}, ["my tests/**", "qa/**"]),
    ({"pyproject.toml": "[tool.pytest]\ntestpaths = ['qa']\npython_files = ['check_*.py']\n"},
     ["qa/**", "**/check_*.py"]),
])
def test_the_guard_covers_the_files_the_pytest_config_makes_tests(tmp_path: Path, files: dict[str, str],
                                                                  want: list[str]) -> None:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    assert set(want) <= set(proposals._python_guard(tmp_path))


def test_a_scalar_ini_options_is_no_pytest_config(tmp_path: Path) -> None:
    """/code-review of PR #67: init stopped with a TypeError."""
    (tmp_path / "pyproject.toml").write_text('[tool.pytest]\nini_options = "x"\n')
    git(tmp_path, "init", "-q", "-b", "main")
    assert "unit" in proposals.propose(tmp_path).checks


def test_the_guard_covers_the_test_files_the_pytest_config_names(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = qa\npython_files = spec_*.py\n")
    (tmp_path / "qa").mkdir()
    (tmp_path / "qa" / "spec_smoke.py").write_text("")
    git(tmp_path, "init", "-q", "-b", "main")
    assert "**/spec_*.py" in proposals.propose(tmp_path).guard_paths


@pytest.mark.parametrize(("on_path", "python"), [
    ({"python", "python3"}, "python"), ({"python3"}, "python3"), ({"python"}, "python"), (set(), "python")])
@pytest.mark.parametrize("files", [{"pyproject.toml": "[project]\nname = 'x'\n", "tests/test_a.py": ""},
                                   {"requirements.txt": "", "tests/test_a.py": ""}])
def test_a_pytest_check_without_a_runner_names_the_python_on_path(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], on_path: set[str], python: str) -> None:
    """In a clean Debian container python -m pytest exited 127 (Debian has python3 only), and check verify refuted
    the commit for it."""
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    monkeypatch.setattr(proposals.shutil, "which", lambda name: f"/usr/bin/{name}" if name in on_path else None)
    assert proposals.propose(tmp_path).checks == {"unit": f"{python} -m pytest -q --junitxml={{junit}}"}
    if "pyproject.toml" in files:  # a runner's form stays as it is
        (tmp_path / "uv.lock").write_text("")
        assert proposals.propose(tmp_path).checks == {"unit": "uv run pytest -q --junitxml={junit}"}


def test_init_names_the_file_its_pytest_check_comes_from(tmp_path: Path, db_url: str) -> None:
    import uuid

    (tmp_path / "requirements.txt").write_text("pytest\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a(): pass\n")
    git(tmp_path, "init", "-q", "-b", "main")
    p = subprocess.run([sys.executable, "-m", "benchbook.cli", "init", "--yes", "--project",
                        f"t-{uuid.uuid4().hex[:10]}"], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "XDG_STATE_HOME": str(tmp_path / "state")})
    assert p.returncode == 0, p.stderr
    assert "checks: unit from requirements.txt" in p.stdout


def test_python_guard_covers_tests_folders_below_the_root(tmp_path: Path) -> None:
    # A field repository keeps its tests in src/<pkg>/modules/<mod>/tests/ with fixture data beside them: the guard
    # init proposes saw the test_*.py files there but not the fixtures or helper modules.
    import tomllib

    from benchbook.config import parse_guard
    from benchbook.core.globs import match_any

    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n[tool.pytest.ini_options]\n")
    (tmp_path / "src" / "pkg" / "tests" / "fixtures").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "tests" / "test_x.py").write_text("def test_x(): pass\n")
    git(tmp_path, "init", "-q", "-b", "main")
    paths = parse_guard(tomllib.loads(proposals.propose(tmp_path).toml())["guard"])[0]
    assert "**/tests/**" in paths
    for guarded in ("src/pkg/tests/fixtures/case.json", "src/pkg/tests/helpers.py", "tests/data.json"):
        assert match_any(guarded, paths), guarded
    assert not match_any("src/pkg/core.py", paths)


T = "def test_x():\n    pass\n"


def pytest_collects(root: Path, ok: tuple[int, ...] = (0, 5)) -> set[str]:
    """The files pytest itself collects at root without arguments (run in this test only: init runs nothing)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "PYTHON"))}
    p = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"], cwd=root,
                       env={**env, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True)
    assert p.returncode in ok, p.stdout
    return {line.split("::")[0] for line in p.stdout.splitlines() if "::" in line}


@pytest.mark.parametrize("files", [
    # the review of PR #67: a folder norecursedirs leaves out, an empty python_files, a file in testpaths
    {"pytest.ini": "[pytest]\nnorecursedirs = tests\n", "tests/test_a.py": T},
    {"pytest.ini": "[pytest]\npython_files =\n", "tests/test_a.py": T},
    {"pytest.ini": "[pytest]\ntestpaths = qa/check.py\n", "qa/check.py": T, "tests/test_b.py": T},
    # a quoted path, a set but empty config and none, pytest's default norecursedirs and a virtual environment
    {"pytest.ini": '[pytest]\ntestpaths = "my tests"\n', "my tests/test_a.py": T, "other/test_b.py": T},
    {"pytest.ini": "[pytest]\n", "tests/test_a.py": T, "x_test.py": T},
    {"tests/test_a.py": T, "build/test_b.py": T, ".hidden/test_c.py": T, "node_modules/p/test_d.py": T,
     "env/pyvenv.cfg": "", "env/test_e.py": T},
    # testpaths a norecursedirs folder (only folders below it are left out), a wildcard, a recursive glob, none found
    {"pytest.ini": "[pytest]\ntestpaths = build\n", "build/test_a.py": T, "build/dist/test_b.py": T},
    {"pytest.ini": "[pytest]\ntestpaths = packages/*/checks\n", "packages/a/checks/test_a.py": T, "tests/test_b.py": T},
    {"pytest.ini": "[pytest]\ntestpaths = src/**/tests\n", "src/a/b/tests/test_a.py": T, "tests/test_b.py": T},
    {"pytest.ini": "[pytest]\ntestpaths = nothere\n", "tests/test_a.py": T},
    # python_files with a folder, and the config file pytest picks
    {"pytest.ini": "[pytest]\npython_files = qa/spec_*.py\n", "qa/spec_a.py": T, "sub/qa/spec_b.py": T,
     "spec_c.py": T, "qa/test_d.py": T},
    {"tox.ini": "[pytest]\npython_files = check_*.py\n", "setup.cfg": "[tool:pytest]\ntestpaths = nothere\n",
     "qa/check_a.py": T, "tests/test_b.py": T},
    {"pyproject.toml": "[tool.pytest]\ntestpaths = ['qa']\n", "tox.ini": "[pytest]\ntestpaths = tests\n",
     "qa/test_a.py": T, "tests/test_b.py": T},
    {"pyproject.toml": "[project]\nname = 'x'\n", "tox.ini": "[pytest]\ntestpaths = tests\n",
     "qa/test_a.py": T, "tests/test_b.py": T},
    # the fourth review: --ignore in addopts leaving out the only tests (pytest collects nothing), the forms of
    # --ignore and --ignore-glob, which pytest does not apply to a testpaths entry, and a pytest.ini with a BOM
    {"pytest.ini": "[pytest]\naddopts = --ignore=qa\n", "qa/test_a.py": T},
    {"pytest.ini": "[pytest]\naddopts = --ignore qa/test_a.py --ignore=./other/\n", "qa/test_a.py": T,
     "other/test_b.py": T, "tests/test_c.py": T},
    {"pytest.ini": "[pytest]\naddopts = --ignore-glob=qa* --ignore-glob=*_c.py\n", "qa/test_a.py": T,
     "tests/test_b.py": T, "tests/test_c.py": T},
    {"pytest.ini": "[pytest]\ntestpaths = qa\naddopts = --ignore=qa\n", "qa/test_a.py": T},
    {"pytest.ini": "\ufeff[pytest]\npython_files = check_*.py\n", "qa/check_a.py": T, "qa/test_b.py": T},
])
def test_init_finds_the_test_files_pytest_collects(tmp_path: Path, files: dict[str, str]) -> None:
    """init's reading of the pytest config against pytest's own collection of the same repository."""
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    found = set(proposals._python_test_files(tmp_path))
    assert found == pytest_collects(tmp_path)
    if "pyproject.toml" not in files:
        assert ("unit" in proposals.propose(tmp_path).checks) is bool(found)


@pytest.mark.parametrize(("files", "note"), [
    # the fourth review of PR #67: init proposed pytest for a config pytest stops on, and for addopts that leave out
    # every test file (pytest collects nothing and exits 5)
    ({"pytest.ini": b"[pytest\ntestpaths = tests\n"}, "pytest cannot read pytest.ini"),
    ({"pytest.ini": b"[pytest]\ntestpaths = \xff\n", "requirements.txt": b""}, "pytest cannot read pytest.ini"),
    ({"pyproject.toml": b"[project]\nname = 'x'\n", "tox.ini": b"[pytest\n"}, "pytest cannot read tox.ini"),
    ({"pytest.ini": b"[pytest]\naddopts = --ignore=tests\n"},
     "the addopts of pytest.ini (--ignore=tests) leave out every test file"),
    ({"pyproject.toml": b"[tool.pytest.ini_options]\naddopts = '--ignore-glob=*/test_*'\n"},
     "the addopts of pyproject.toml (--ignore-glob=*/test_*) leave out every test file"),
    # the review of PR #67 (growth-launch): iniconfig, pytest's ini reader, refuses a name or a section given twice
    # and a line with neither '=' nor ':'; pytest refuses an unclosed quote in an option it splits, and a string where
    # a TOML table it reads natively needs a list. configparser read them all.
    ({"pytest.ini": b"[pytest]\naddopts = -q\naddopts = -v\n"}, "pytest cannot read pytest.ini"),
    ({"pyproject.toml": b"[project]\nname = 'x'\n",
      "tox.ini": b"[pytest]\ntestpaths = tests\n\n[pytest]\naddopts = -q\n"}, "pytest cannot read tox.ini"),
    ({"pytest.ini": b"[pytest]\ntestpaths = tests\nstray line\n"}, "pytest cannot read pytest.ini"),
    ({"pytest.ini": b'[pytest]\naddopts = -k "test_a\n'}, "pytest cannot read pytest.ini"),
    ({"setup.cfg": b"[tool:pytest]\npython_files = 'test_*.py\n"}, "pytest cannot read setup.cfg"),
    ({"pyproject.toml": b"[tool.pytest.ini_options]\naddopts = \"-k 'test_a\"\n"}, "pytest cannot read pyproject.toml"),
    ({"pytest.toml": b"[pytest]\naddopts = '-q'\n"}, "pytest cannot read pytest.toml"),
    ({"pyproject.toml": b"[tool.pytest]\ntestpaths = 'tests'\n"}, "pytest cannot read pyproject.toml"),
])
def test_init_proposes_no_pytest_check_that_cannot_run(tmp_path: Path, files: dict[str, bytes], note: str) -> None:
    for name, data in {**files, "tests/test_a.py": T.encode()}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(data)
    git(tmp_path, "init", "-q", "-b", "main")
    assert pytest_collects(tmp_path, ok=(0, 1, 4, 5)) == set()
    prop = proposals.propose(tmp_path)
    assert "unit" not in prop.checks and any(note in n for n in prop.notes), prop.notes


def test_an_unreadable_pytest_config_gets_no_check_whatever_it_names(tmp_path: Path) -> None:
    """/code-review: pytest.ini does not parse and names python_files = check_*.py, so pytest's default collection
    finds no test file; init proposed pyproject.toml's pytest check, which stops on the ini on every commit."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    (tmp_path / "pytest.ini").write_text("[pytest\npython_files = check_*.py\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "check_api.py").write_text(T)
    git(tmp_path, "init", "-q", "-b", "main")
    prop = proposals.propose(tmp_path)
    assert "unit" not in prop.checks
    assert any("pytest cannot read pytest.ini" in n for n in prop.notes), prop.notes


@pytest.mark.parametrize(("folder", "files"), [
    # the fourth review of PR #67: fnmatch's '*' crosses '/', so qa/*spec.py collects qa/nested/example_spec.py
    ("repo", {"pytest.ini": "[pytest]\npython_files = qa/*spec.py\n", "qa/nested/example_spec.py": T,
              "qa/a_spec.py": T}),
    ("repo", {"pytest.ini": "[pytest]\npython_files = sub*/check_*.py\n", "sub/deep/x/check_a.py": T,
              "subway/check_b.py": T}),
    # a folder above the repository named as the pattern's: pytest matches the absolute path
    ("qa/repo", {"pytest.ini": "[pytest]\npython_files = qa/*_spec.py\n", "x_spec.py": T}),
])
def test_the_guard_covers_every_file_pytest_collects(tmp_path: Path, folder: str, files: dict[str, str]) -> None:
    from benchbook.core.globs import match_any

    root = tmp_path / folder
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, "init", "-q", "-b", "main")
    collected = pytest_collects(root)
    assert collected and set(proposals._python_test_files(root)) == collected
    guard = proposals.propose(root).guard_paths
    assert [f for f in sorted(collected) if not match_any(f, guard)] == []


def test_a_doctest_option_in_the_config_pytest_reads_keeps_the_proposal(tmp_path: Path) -> None:
    """/code-review of PR #67: --doctest-modules in setup.cfg, read by pytest since pyproject.toml has no pytest table,
    collects the package's doctests though its testpaths does not exist; init said there were no tests."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n\n[project.optional-dependencies]\n"
                                             "test = ['pytest']\n")
    (tmp_path / "setup.cfg").write_text("[tool:pytest]\ntestpaths = tests\naddopts = --doctest-modules\n")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text('def one():\n    """\n    >>> one()\n    1\n    """\n    return 1\n')
    git(tmp_path, "init", "-q", "-b", "main")
    prop = proposals.propose(tmp_path)
    assert "unit" in prop.checks and prop.no_tests is None


@pytest.mark.parametrize(("files", "name"), [
    ({"pyproject.toml": b"[tool.pytest.ini_options]\ntestpaths = ['\xff']\n", "tox.ini": b"[pytest]\n"},
     "pyproject.toml"),
    ({"pytest.ini": b"[pytest]\ntestpaths = \xff\n"}, "pytest.ini"),
])
def test_a_config_that_is_not_utf8_is_unreadable(tmp_path: Path, files: dict[str, bytes], name: str) -> None:
    """/code-review of PR #67: pytest stops on it, and init read it as empty (or went on to the next file)."""
    from benchbook.checks import pytestcfg

    for n, data in files.items():
        (tmp_path / n).write_bytes(data)
    assert pytestcfg.find_on_disk(tmp_path) == pytestcfg.Config(name, unreadable=True)
