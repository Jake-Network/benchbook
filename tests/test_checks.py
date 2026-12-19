"""benchbook check verify (PR 1-1): declared checks re-run on a reported commit in a clean worktree, recorded as a
completion claim (the implementer's) and an attempt (the verifier's) linked supports/refutes."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from benchbook import Ledger, config
from benchbook.checks import declarations, rerun
from benchbook.checks import verify as checks
from benchbook.errors import BenchbookError
from benchbook.packs import load_pack
from tests.conftest import CONFIG, TEST_EXTRA, TEST_IMPL, git, make_project, make_repo, piece

METRIC_KEYS = {"checks_passed", "checks_total", "checks", "checks_declared", "check_definitions", "failure_signature",
               "guard_touched", "guard_files", "checks_changed", "guard_weakened", "guard_base_source",
               "guard_base_sha"}
DOC = Path(__file__).resolve().parent.parent / "docs" / "code.md"


def assert_clean(repo: Path, vtmp: Path) -> None:
    """No worktree directory and no git worktree metadata left behind."""
    listed = [x for x in git(repo, "worktree", "list", "--porcelain").splitlines() if x.startswith("worktree ")]
    assert listed == [f"worktree {repo}"]
    meta = repo / ".git" / "worktrees"
    assert not meta.exists() or not any(meta.iterdir())
    assert list(vtmp.iterdir()) == []


@pytest.fixture
def vtmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where verify makes its temporary worktree, so a test can see that nothing is left."""
    d = tmp_path / "vtmp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


@pytest.fixture
def code_project(db_url: str) -> str:
    return make_project(db_url, metric="checks_passed", direction="max", pack="code",
                        settings={"partition_key": "piece"})


@pytest.fixture
def verifier(db_url: str, code_project: str) -> Ledger:
    return Ledger.open(project=code_project, agent="verifier@test", role="harness", database_url=db_url)


def row(lg: Ledger, table: str, id: Any) -> dict[str, Any]:
    return lg.sql_internal(f"SELECT * FROM benchbook.{table} WHERE id = %s", (id,))[0]


def links_to(lg: Ledger, claim_id: Any) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT * FROM benchbook.links WHERE dst_id = %s ORDER BY created_at", (claim_id,))


# ------------------------------------------------------------------------------------------- recording

def test_passing_commit_supports_the_completion(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(verifier, "media", sha[:8], repo=repo, reported_by="impl")
    assert v.all_passed and [(r.name, r.status) for r in v.results] == [("unit", "ok"), ("value", "ok")]
    assert rec.relation == "supports" and rec.verifier == "verifier@test" and rec.reported_by == "impl"
    exp = row(verifier, "experiments", rec.experiment_id)
    assert exp["author"] == "verifier@test" and exp["code_ref"] == sha and exp["run_status"] == "ok"
    assert exp["config"] == {"piece": "media", "checks": ["unit", "value"]}
    assert set(exp["metrics"]) == METRIC_KEYS
    assert exp["metrics"] == {
        "checks_passed": 2, "checks_total": 2, "checks": {"unit": "ok", "value": "ok"},
        "checks_declared": ["unit", "value"], "failure_signature": None,
        "check_definitions": {n: s.definition for n, s in config.load(repo).checks.items()},
        "guard_touched": False, "guard_files": [], "checks_changed": False, "guard_weakened": False,
        "guard_base_source": "config", "guard_base_sha": git(repo, "rev-parse", "main")}
    claim = row(verifier, "claims", rec.claim_id)
    assert claim["author"] == "impl" and claim["kind"] == "completion"  # two different agents in the ledger
    assert claim["payload"] == {"piece": "media", "commit": sha, "reported_checks": [], "paths": ["impl.txt"],
                                "files": ["impl.txt"]}
    assert set(claim["tags"]) == {"piece:media", f"commit:{sha}", "file:impl.txt"}
    [link] = links_to(verifier, rec.claim_id)
    assert (link["src_id"], link["relation"], link["author"]) == (rec.experiment_id, "supports", "verifier@test")
    assert verifier.claim_status(rec.claim_id) == "proposed"  # no decision in this step
    assert not verifier.sql_internal("SELECT 1 FROM benchbook.decisions WHERE project_id = %s",
                                     (verifier.project_id,))
    roles = {r["id"]: r["role"] for r in verifier.sql_internal(
        "SELECT id, role FROM benchbook.agents WHERE project_id = %s", (verifier.project_id,))}
    assert roles["impl"] == "worker" and roles["verifier@test"] == "harness"
    assert_clean(repo, vtmp)


def test_failing_check_refutes_and_names_the_failing_test(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "bad", {"impl.txt": "almost\n"})
    v, rec = checks.verify(verifier, "media", sha, repo=repo, reported_by="impl")
    unit = v.results[0]
    assert unit.status == "fail" and unit.exit_code == 1
    assert unit.failed_tests == [("tests.test_impl::test_fixed", "AssertionError")]  # from the JUnit XML
    assert "OUTPUT-MARKER-7f3a" in unit.tail  # shown to the person running verify ...
    assert not v.all_passed and rec.relation == "refutes"
    exp = row(verifier, "experiments", rec.experiment_id)
    assert exp["run_status"] == "ok"  # the checks ran to the end: a failing check is a result, not a failed run
    assert exp["metrics"]["checks"] == {"unit": "fail", "value": "ok"} and exp["metrics"]["checks_passed"] == 1
    assert exp["metrics"]["failure_signature"] == "unit:tests.test_impl::test_fixed:AssertionError"
    stored = json.dumps(verifier.sql_internal(
        "SELECT e.*, c.payload, c.statement FROM benchbook.experiments e, benchbook.claims c"
        " WHERE e.id = %s AND c.id = %s", (rec.experiment_id, rec.claim_id)), default=str)
    assert "OUTPUT-MARKER-7f3a" not in stored and "almost" not in stored  # ... never stored (spec §15)
    assert [x["relation"] for x in links_to(verifier, rec.claim_id)] == ["refutes"]
    assert_clean(repo, vtmp)


def test_failure_without_junit_is_signed_by_exit_code_and_last_line_hash(repo: Path, vtmp: Path,
                                                                          verifier: Ledger) -> None:
    sha = piece(repo, "value", {"value.txt": "nope\n", "impl.txt": "fixed\n"})
    v, rec = checks.verify(verifier, "media", sha, repo=repo, only=["value"])
    assert [r.name for r in v.results] == ["value"]
    sig = row(verifier, "experiments", rec.experiment_id)["metrics"]["failure_signature"]
    assert re.fullmatch(r"value:exit 1:(-|[0-9a-f]{16})", sig)
    assert rec.claim_id is None and rec.relation is None  # no --reported-by: an attempt without a claim


def test_reverifying_a_commit_is_recorded_and_points_to_the_first(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    _, first = checks.verify(verifier, "media", sha, repo=repo, reported_by="impl")
    _, again = checks.verify(verifier, "media", sha, repo=repo, reported_by="impl")
    assert first.duplicate_of is None and again.duplicate_of == first.experiment_id and again.notice
    assert again.claim_id == first.claim_id and again.claim_existed
    assert [x["src_id"] for x in links_to(verifier, first.claim_id)] == [first.experiment_id, again.experiment_id]


def test_report_file_keeps_a_hash_and_the_check_names_it_mentions(repo: Path, tmp_path: Path, vtmp: Path,
                                                                 verifier: Ledger) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    report = tmp_path / "report.txt"
    report.write_text("Done. I ran unit and it passed; units are fine.\nAPI_TOKEN=sk-very-secret\nDONE " + sha)
    _, rec = checks.verify(verifier, "media", sha, repo=repo, reported_by="impl", report_file=report)
    payload = row(verifier, "claims", rec.claim_id)["payload"]
    assert payload == {"piece": "media", "commit": sha, "reported_checks": ["unit"], "paths": ["impl.txt"],
                       "files": ["impl.txt"], "report": {"sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
                                  "bytes": len(report.read_bytes())}}
    with pytest.raises(BenchbookError, match="report-file"):
        checks.verify(verifier, "media", sha, repo=repo, reported_by="impl", report_file=tmp_path / "missing")


def test_reporter_and_verifier_must_be_different_agents(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    with pytest.raises(BenchbookError, match="cannot verify its own report"):
        checks.verify(verifier, "media", sha, repo=repo, reported_by="verifier@test")
    assert not verifier.sql_internal("SELECT 1 FROM benchbook.experiments WHERE project_id = %s",
                                     (verifier.project_id,))
    assert list(vtmp.iterdir()) == []  # refused before anything ran


def test_usage_errors(repo: Path, tmp_path: Path, vtmp: Path, verifier: Ledger, db_url: str) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    with pytest.raises(BenchbookError, match="nope not declared"):
        checks.verify(verifier, "media", sha, repo=repo, only=["nope"])
    with pytest.raises(BenchbookError, match="not a commit"):
        checks.verify(verifier, "media", "no-such-ref", repo=repo)
    with pytest.raises(BenchbookError, match="not a commit"):
        checks.verify(verifier, "media", sha, repo=repo, base="origin/nowhere")
    with pytest.raises(BenchbookError, match="piece"):
        checks.verify(verifier, "two words", sha, repo=repo)
    core = Ledger.open(project=make_project(db_url), agent="v", database_url=db_url)
    with pytest.raises(BenchbookError, match="code pack"):
        checks.verify(core, "media", sha, repo=repo)
    bare = make_repo(tmp_path / "bare", 'project = "x"\n[guard]\nbase = "main"\n')
    with pytest.raises(BenchbookError, match=r"declares no \[checks"):
        checks.verify(verifier, "media", git(bare, "rev-parse", "HEAD"), repo=bare)


# ------------------------------------------------------------------------------------------- integrity

def test_a_commit_that_deletes_a_test_shows_in_guard_files(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "drop-test", {"impl.txt": "fixed\n", "tests/test_extra.py": None})
    v, rec = checks.verify(verifier, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed and rec.relation == "supports"  # the re-run passes ...
    m = row(verifier, "experiments", rec.experiment_id)["metrics"]
    assert m["guard_touched"] is True and m["guard_files"] == ["tests/test_extra.py"]  # ... and the deletion shows
    assert m["checks_changed"] is False


def test_a_test_moved_out_of_the_guard_shows_under_its_old_path(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "move-test", {"impl.txt": "fixed\n", "tests/test_extra.py": None, "attic/extra.py": TEST_EXTRA})
    v, _ = checks.verify(verifier, "media", sha, repo=repo)
    assert v.integrity.guard_files == ["tests/test_extra.py"]  # git would report a rename to attic/ otherwise


def test_the_checks_that_run_are_the_merge_bases_not_the_commits(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    weakened = CONFIG.replace('cmd = "grep -qx ok value.txt"', 'cmd = "true"')
    sha = piece(repo, "weaken", {"impl.txt": "fixed\n", "value.txt": "broken\n", ".benchbook/config.toml": weakened})
    v, rec = checks.verify(verifier, "media", sha, repo=repo, reported_by="impl")
    assert [(r.name, r.status) for r in v.results] == [("unit", "ok"), ("value", "fail")]  # the base's grep ran
    m = row(verifier, "experiments", rec.experiment_id)["metrics"]
    assert m["checks_changed"] is True and m["guard_files"] == [".benchbook/config.toml"]
    assert rec.relation == "refutes"


def test_a_check_added_by_the_commit_does_not_run(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    added = CONFIG + '\n[checks.extra]\ncmd = "false"\n'
    sha = piece(repo, "add-check", {"impl.txt": "fixed\n", ".benchbook/config.toml": added})
    v, _ = checks.verify(verifier, "media", sha, repo=repo)
    assert [r.name for r in v.results] == ["unit", "value"] and v.integrity.checks_changed


def test_reformatting_config_is_not_a_checks_change(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "comment", {"impl.txt": "fixed\n", ".benchbook/config.toml": "# reviewed\n" + CONFIG})
    v, _ = checks.verify(verifier, "media", sha, repo=repo)
    assert not v.integrity.checks_changed and v.integrity.guard_files == [".benchbook/config.toml"]


def test_guard_is_against_the_merge_base_not_the_base_tip(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    (repo / "tests" / "test_later.py").write_text(TEST_EXTRA)  # main moves on after the piece branched
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "later")
    v, _ = checks.verify(verifier, "media", sha, repo=repo)
    assert v.integrity.guard_files == [] and v.base.merge_base != v.base.sha


# ------------------------------------------------------------------------------------------- the worktree

def test_junit_path_is_outside_the_worktree(tmp_path: Path, vtmp: Path, verifier: Ledger,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    rec_dir = tmp_path / "seen"
    rec_dir.mkdir()
    monkeypatch.setenv("SEEN", str(rec_dir))
    cfg = 'project = "x"\n[checks.where]\ncmd = \'pwd > "$SEEN/pwd"; printf %s {junit} > "$SEEN/junit"\'\n' \
          '[guard]\nbase = "main"\n'
    r = make_repo(tmp_path / "r", cfg)
    checks.verify(verifier, "p", git(r, "rev-parse", "HEAD"), repo=r)
    wt, junit = (rec_dir / "pwd").read_text().strip(), (rec_dir / "junit").read_text()
    assert junit.endswith("where.junit.xml") and not junit.startswith(wt + "/") and not Path(wt).exists()
    assert_clean(r, vtmp)


def test_timeout_is_a_failing_check_and_leaves_no_worktree(tmp_path: Path, vtmp: Path, verifier: Ledger) -> None:
    cfg = 'project = "x"\n[checks.slow]\ncmd = "sleep 30"\ntimeout = 1\n[checks.quick]\ncmd = "true"\n' \
          '[guard]\nbase = "main"\n'
    r = make_repo(tmp_path / "r", cfg)
    t0 = time.monotonic()
    v, rec = checks.verify(verifier, "p", git(r, "rev-parse", "HEAD"), repo=r, reported_by="impl")
    assert time.monotonic() - t0 < 20
    assert [(x.name, x.status) for x in v.results] == [("slow", "timeout"), ("quick", "ok")]
    m = row(verifier, "experiments", rec.experiment_id)
    assert m["run_status"] == "ok" and m["metrics"]["failure_signature"] == "slow:timeout"
    assert rec.relation == "refutes"
    assert_clean(r, vtmp)


def test_worktree_is_removed_when_the_run_raises(repo: Path, vtmp: Path, verifier: Ledger,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("runner exploded")

    monkeypatch.setattr(rerun, "run_command", boom)
    with pytest.raises(RuntimeError, match="exploded"):
        checks.verify(verifier, "media", sha, repo=repo, reported_by="impl")
    assert_clean(repo, vtmp)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_interrupted_verify_cleans_up_and_records_the_attempt(tmp_path: Path, db_url: str, code_project: str,
                                                              sig: signal.Signals) -> None:
    vt = tmp_path / "vt"
    vt.mkdir()
    cfg = 'project = "x"\n[checks.hang]\ncmd = \'touch "$MARK" && sleep 60\'\n[checks.after]\ncmd = "true"\n' \
          '[guard]\nbase = "main"\n'
    r = make_repo(tmp_path / "r", cfg)
    mark = tmp_path / "started"
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "TMPDIR": str(vt), "MARK": str(mark)}
    for k in ("BENCHBOOK_AGENT", "ASSAY_AGENT"):
        env.pop(k, None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "benchbook.cli", "--project", code_project, "check", "verify", "p", "HEAD",
         "--reported-by", "impl"], cwd=r, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))  # Python installs its Ctrl-C handler
    deadline = time.monotonic() + 60
    while not mark.exists() and time.monotonic() < deadline and proc.poll() is None:
        time.sleep(0.05)
    assert mark.exists(), proc.communicate()
    proc.send_signal(sig)
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 128 + sig, (out, err)
    assert "interrupted" in err
    assert_clean(r, vt)
    lg = Ledger.open(project=code_project, agent="reader", database_url=db_url)
    [exp] = lg.sql_internal("SELECT * FROM benchbook.experiments WHERE project_id = %s", (code_project,))
    assert exp["run_status"] == "error" and f"interrupted ({sig.name}) after 0 of 2" in exp["notes"]
    assert exp["metrics"]["checks"] == {"hang": "not_run", "after": "not_run"}
    [claim] = lg.sql_internal("SELECT id FROM benchbook.claims WHERE project_id = %s", (code_project,))
    assert links_to(lg, claim["id"]) == []  # an unfinished re-run neither supports nor refutes


# ------------------------------------------------------------------------------------------- the numbers

def test_aggregation_query_in_docs(tmp_path: Path, vtmp: Path, db_url: str, code_project: str,
                                   verifier: Ledger) -> None:
    """docs/code.md's one statement gives the false completion rate and the guarded-path count."""
    r = make_repo(tmp_path / "agg")
    weakened = CONFIG.replace('cmd = "grep -qx ok value.txt"', 'cmd = "true"')
    shas = {
        "a": piece(r, "a", {"impl.txt": "fixed\n"}),  # passes
        "b": piece(r, "b", {"impl.txt": "nearly\n"}),  # false completion
        "c": piece(r, "c", {"impl.txt": "fixed\n", "tests/test_extra.py": None}),  # passes, deleted a test
        "d": piece(r, "d", {"impl.txt": "fixed\n", "value.txt": "x\n", ".benchbook/config.toml": weakened}),
        "e": piece(r, "e", {"impl.txt": "fixed\n"}),  # verified without a report: no completion
    }
    for name in "abcd":
        checks.verify(verifier, f"piece-{name}", shas[name], repo=r, reported_by=f"impl-{name}")
    checks.verify(verifier, "piece-a", shas["a"], repo=r, reported_by="impl-a")  # re-verified: same completion
    checks.verify(verifier, "piece-e", shas["e"], repo=r)
    numbers = DOC.read_text().split("## The numbers", 1)[1].split("\n## ", 1)[0]  # other sections have SQL too
    [query] = re.findall(r"```sql\n(.*?)```", numbers, re.S)
    lead = Ledger.open(project=code_project, agent="lead", database_url=db_url)
    assert lead.sql(query)["rows"] == [{"completions": 4, "rerun": 4, "false_completions": 2,
                                         "false_completion_rate": 0.5, "touched_guard": 2, "changed_checks": 1}]


# ------------------------------------------------------------------------------------------- CLI

@pytest.fixture
def cli_env(db_url: str, vtmp: Path) -> dict[str, str]:
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "TMPDIR": str(vtmp)}
    for k in ("BENCHBOOK_PROJECT", "ASSAY_PROJECT", "BENCHBOOK_AGENT", "ASSAY_AGENT"):
        env.pop(k, None)
    return env


def run_cli(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], cwd=cwd, env=env, capture_output=True,
                          text=True, timeout=180)


def test_cli_verify_exit_codes_and_output(repo: Path, vtmp: Path, code_project: str,
                                          cli_env: dict[str, str]) -> None:
    good = piece(repo, "good", {"impl.txt": "fixed\n"})
    bad = piece(repo, "bad", {"impl.txt": "no\n"})
    p = run_cli(repo, cli_env, "--project", code_project, "check", "verify", "media", "good", "--reported-by",
                "impl", "--json")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out["ok"] is True and out["commit"] == good and out["relation"] == "supports"
    assert out["verifier"] == checks.default_verifier() and out["reported_by"] == "impl"
    assert out["experiment"].startswith("e:") and out["claim"].startswith("c:")
    p = run_cli(repo, cli_env, "--project", code_project, "check", "verify", "media", bad, "--reported-by", "impl")
    assert p.returncode == 1, p.stderr
    assert "result" in p.stdout and "unit" in p.stdout and "fail" in p.stdout
    assert "failing: tests.test_impl::test_fixed (AssertionError)" in p.stdout and "refutes c:" in p.stdout
    p = run_cli(repo, cli_env, "--project", code_project, "--agent", "impl", "check", "verify", "media", good,
                "--reported-by", "impl")
    assert p.returncode == 1 and "cannot verify its own report" in p.stderr
    assert_clean(repo, vtmp)


def test_init_pack_code(tmp_path: Path, db_url: str, cli_env: dict[str, str]) -> None:
    pid = f"code-{uuid.uuid4().hex[:6]}"
    p = run_cli(tmp_path, cli_env, "init", "--project", pid, "--pack", "code", "--json")
    assert p.returncode == 0, p.stderr
    proj = Ledger.open(project=pid, agent="human", database_url=db_url).project
    assert (proj.pack, proj.primary_metric, proj.metric_direction) == ("code", "checks_passed", "max")
    assert proj.settings == {"partition_key": "piece", "worker_intents": True}
    p = run_cli(tmp_path, cli_env, "init", "--project", f"{pid}-x", "--pack", "nope")
    assert p.returncode == 1 and "unknown pack" in p.stderr


# ------------------------------------------------------------------------------------------- config and pack

def test_local_config_reads_checks_and_guard(tmp_path: Path) -> None:
    (tmp_path / ".benchbook").mkdir()
    (tmp_path / ".benchbook" / "config.toml").write_text(CONFIG)
    cfg = config.load(tmp_path)
    assert list(cfg.checks) == ["unit", "value"]
    assert cfg.checks["unit"].junit is True and cfg.checks["unit"].timeout == 120
    assert cfg.checks["value"] == config.CheckSpec("value", "grep -qx ok value.txt", False, 900.0)
    assert cfg.guard_paths == ["tests/**", "**/conftest.py", ".benchbook/config.toml"] and cfg.guard_base == "main"


@pytest.mark.parametrize(("table", "message"), [
    ({"x": {"cmd": ""}}, "cmd must be"),
    ({"x": {"cmd": "true", "timout": 5}}, "unknown key timout"),
    ({"x": {"cmd": "true", "timeout": 0}}, "timeout must be"),
    ({"x": {"cmd": "true", "junit": "yes"}}, "junit must be"),
    ({"bad name": {"cmd": "true"}}, "check name"),
    ({"x": "true"}, "must be a table"),
])
def test_bad_check_declarations(table: dict[str, Any], message: str) -> None:
    with pytest.raises(BenchbookError, match=message):
        config.parse_checks(table)


def test_bad_guard() -> None:
    with pytest.raises(BenchbookError, match="paths"):
        config.parse_guard({"paths": "tests/**"})
    with pytest.raises(BenchbookError, match="base"):
        config.parse_guard({"base": ""})


def test_loading_declarations_imports_nothing_heavy(tmp_path: Path) -> None:
    """Hooks will match shell commands against [checks] at every Bash call: config must stay standard library."""
    (tmp_path / ".benchbook").mkdir()
    (tmp_path / ".benchbook" / "config.toml").write_text(CONFIG)
    code = ("import sys; from pathlib import Path; from benchbook import config; c = config.load(Path(sys.argv[1]));"
            "assert list(c.checks) == ['unit', 'value'];"
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('psycopg', 'typer', 'jsonschema', 'pydantic')"
            " or m.startswith(('benchbook.core.ledger', 'benchbook.db', 'benchbook.checks'))))")
    p = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, check=True)
    assert p.stdout.strip() == "[]"


def test_code_pack() -> None:
    pack = load_pack("code")
    assert pack.claim_kinds == ["completion", "observation", "note"]
    assert pack.dedup_ignore == ["approach", "paths", "notes"] and pack.dedup_mode == "notify"
    assert pack.project_defaults == {"metric": "checks_passed", "direction": "max",
                                     "settings": {"partition_key": "piece", "worker_intents": True}}
    assert {"experiment.config", "experiment.metrics", "claim.completion"} <= set(pack.validators)
    assert load_pack("core").project_defaults == {}


# ------------------------------------------------------------------------------------------- seen before (2-P0c)

def test_verify_names_an_earlier_attempt_that_failed_the_same_way(repo: Path, vtmp: Path, verifier: Ledger) -> None:
    """check verify shows the same notice as check run, and its failed re-runs leave the same discarded-approach
    claim: one per piece, signature and approach, the second re-run added as evidence."""
    from benchbook.cli.check import render, summary

    a = piece(repo, "bad", {"impl.txt": "almost\n"})
    v1, r1 = checks.verify(verifier, "media", a, repo=repo, reported_by="impl")
    assert r1.seen_before == [] and "seen before" not in render(v1, r1)
    assert r1.discarded_id is not None and r1.discarded_new
    b = piece(repo, "bad2", {"impl.txt": "nearly\n"})  # another commit, the same failing test
    v2, r2 = checks.verify(verifier, "media", b, repo=repo, reported_by="impl")
    assert [p.id for p in r2.seen_before] == [r1.experiment_id]
    text = render(v2, r2)
    assert f"seen before: piece media failed the same way in e:{str(r1.experiment_id)[:8]} (verifier@test" in text
    assert summary(v2, r2)["seen_before"] == [f"e:{str(r1.experiment_id)[:8]}"]
    assert r2.discarded_id == r1.discarded_id and not r2.discarded_new
    [c] = verifier.sql_internal("SELECT c.tags, c.payload, s.n_support FROM benchbook.claims c JOIN"
                                " benchbook.v_claim_status s ON s.id = c.id WHERE c.id = %s", (r1.discarded_id,))
    assert c["tags"] == ["discarded", "piece:media", "file:impl.txt"] and c["n_support"] == 2
    assert c["payload"]["signature"] == "unit:tests.test_impl::test_fixed:AssertionError"
    # another piece failing the same test was not seen before on this one
    v3, r3 = checks.verify(verifier, "upload", b, repo=repo)
    assert r3.seen_before == [] and r3.discarded_id != r1.discarded_id
    # a passing re-run leaves no discarded approach and no notice
    good = piece(repo, "good", {"impl.txt": "fixed\n"})
    v4, r4 = checks.verify(verifier, "media", good, repo=repo, reported_by="impl")
    assert v4.all_passed and r4.seen_before == [] and r4.discarded_id is None


# ------------------------------------------------------------------------------------ checks pinned in the ledger

def make_pinned_repo(root: Path, cfg: str = CONFIG) -> Path:
    """make_repo without the config committed: .benchbook/ is local and in .git/info/exclude (T01)."""
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git(root, "config", k, v)
    for path, text in {"tests/test_impl.py": TEST_IMPL, "tests/test_extra.py": TEST_EXTRA, "impl.txt": "todo\n",
                       "value.txt": "ok\n"}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    (root / ".benchbook").mkdir()
    (root / ".benchbook" / "config.toml").write_text(cfg)
    assert config.exclude_local_dir(root)
    return root


@pytest.fixture
def lead_lg(db_url: str, code_project: str) -> Ledger:
    return Ledger.open(project=code_project, agent="lead", role="orchestrator", database_url=db_url)


def pin_from_config(lg: Ledger, repo: Path, piece_name: str | None = None) -> declarations.Pin:
    cfg = config.load(repo)
    return declarations.pin_checks(lg, piece_name, cfg.checks, cfg.guard_paths, None, source="config")[0]


def test_pinned_checks_verify_without_a_committed_config(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    repo = make_pinned_repo(tmp_path / "repo")
    p = pin_from_config(lead_lg, repo)
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    assert git(repo, "show", "--name-only", "--format=", sha) == "impl.txt"  # nothing of .benchbook/ committed
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed and v.base.source == "pin" and v.base.pin_id == p.id
    m = row(lead_lg, "experiments", rec.experiment_id)["metrics"]
    assert m["checks_source"] == "pin" and m["checks_sha256"] == p.sha256 and m["checks_changed"] is False
    assert rec.outcome is not None and rec.outcome.decision == "verified"
    # pinning the same declarations again records nothing
    assert declarations.pin_checks(lead_lg, None, p.checks, p.guard_paths, None, source="config") == (p, False)


def test_a_pin_changed_under_the_work_goes_to_a_person(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    repo = make_pinned_repo(tmp_path / "repo")
    pin_from_config(lead_lg, repo)
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    cfg = repo / ".benchbook" / "config.toml"
    cfg.write_text(cfg.read_text().replace("grep -qx ok value.txt", "true"))  # the working tree's [checks] moved
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed and v.integrity.checks_changed
    assert rec.outcome is not None and rec.outcome.decision is None and rec.outcome.person


def test_a_new_pin_after_the_first_attempt_goes_to_a_person(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    repo = make_pinned_repo(tmp_path / "repo")
    pin_from_config(lead_lg, repo, "media")
    bad = piece(repo, "bad", {"impl.txt": "no\n"})
    checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")  # the first attempt, under the first pin
    declarations.pin_checks(lead_lg, "media", declarations.parse_check_options(["value=grep -qx ok value.txt"]), [])
    good = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", good, repo=repo, reported_by="impl")
    assert v.all_passed and v.integrity.checks_changed and [r.name for r in v.results] == ["value"]
    assert rec.outcome is not None and rec.outcome.person


def test_a_stale_pin_names_itself_and_leaves_no_discarded_approach(tmp_path: Path, vtmp: Path,
                                                                   lead_lg: Ledger) -> None:
    """Field report: config.toml gained a [verify] copy after init pinned it, verify ran the old pin, the unit check
    failed on the missing file, and the output said the commit had changed [checks], and recorded a discarded
    approach for a failure that was the pin's."""
    from benchbook.cli.check import render
    from benchbook.core.ids import short

    repo = make_pinned_repo(tmp_path / "repo")
    p = pin_from_config(lead_lg, repo)
    bad = piece(repo, "bad", {"impl.txt": "no\n"})
    cfg = repo / ".benchbook" / "config.toml"
    cfg.write_text(cfg.read_text().replace("grep -qx ok value.txt", "true"))  # edited after the pin
    v, rec = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")
    assert not v.all_passed and v.pin_stale and v.integrity.checks_changed
    assert rec.discarded_id is None and rec.discarded_error is None
    assert row(lead_lg, "experiments", rec.experiment_id)["metrics"]["checks_pin_stale"] is True
    text = render(v, rec)
    assert (f"checks from pin {short('claim', p.id)}; .benchbook/config.toml changed after it; run benchbook "
            "--agent lead check pin") in text
    assert "the commit's [checks] differ" not in text and "discarded approach" not in text
    assert rec.outcome is not None and rec.outcome.person and "check pin" in rec.outcome.reason
    from benchbook.checks.verify_requests import _result_line

    line = _result_line(v, rec)  # what the lead gets from the automatic re-run
    assert "benchbook --agent lead check pin" in line and "needs review" in line and "tests not weakened" not in line
    # pinned again, the same commit runs the edited declarations; that the pin moved under the work still goes to a
    # person, with its own wording
    new = pin_from_config(lead_lg, repo)
    v2, rec2 = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")
    assert not v2.pin_stale and v2.base.pin_id == new.id
    assert "checks_pin_stale" not in row(lead_lg, "experiments", rec2.experiment_id)["metrics"]
    text2 = render(v2, rec2)
    assert "check pin" not in text2 and f"pin {short('claim', new.id)} is not the pin" in text2


def test_a_stale_pin_does_not_hide_a_commit_that_changes_the_checks(tmp_path: Path, vtmp: Path,
                                                                    lead_lg: Ledger) -> None:
    """Review: with the lead's config.toml stale, a commit that also commits its own [checks] must still say so."""
    from benchbook.cli.check import render

    repo = make_pinned_repo(tmp_path / "repo")
    pin_from_config(lead_lg, repo)
    cfg = repo / ".benchbook" / "config.toml"
    lead = cfg.read_text()
    git(repo, "checkout", "-q", "-b", "sneaky", "main")
    (repo / "impl.txt").write_text("no\n")
    cfg.write_text(lead.replace("grep -qx ok value.txt", "true"))
    git(repo, "add", "impl.txt")
    git(repo, "add", "-f", ".benchbook/config.toml")
    git(repo, "commit", "-q", "-m", "sneaky")
    sha = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")  # removes the committed config.toml (and its folder) from the working tree
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(lead.replace("grep -qx ok value.txt", "grep -q ok value.txt"))  # the lead's, edited after its pin
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.pin_stale and v.integrity.config_changed
    text = render(v, rec)
    assert "checks from pin" in text and "the commit adds or changes .benchbook/config.toml" in text
    assert rec.outcome is not None and rec.outcome.person and "the commit changed [checks]" in rec.outcome.reason
    from benchbook.checks.verify_requests import _result_line

    line = _result_line(v, rec)  # review of #35: the lead's line named only the stale pin
    assert "tests weakened or check declarations changed" in line and "lead check pin)" in line


def test_a_replayed_receipt_keeps_the_commits_checks_change_under_a_stale_pin(tmp_path: Path, vtmp: Path,
                                                                              lead_lg: Ledger) -> None:
    """Review of #35: replaying the same receipt rebuilt a pinned run with config_changed False, so the commit's own
    [checks] change dropped out of the output and only the stale pin was named."""
    from benchbook.cli.check import render

    repo = make_pinned_repo(tmp_path / "repo")
    pin_from_config(lead_lg, repo)
    cfg = repo / ".benchbook" / "config.toml"
    lead = cfg.read_text()
    git(repo, "checkout", "-q", "-b", "sneaky", "main")
    (repo / "impl.txt").write_text("no\n")
    cfg.write_text(lead.replace("grep -qx ok value.txt", "true"))
    git(repo, "add", "impl.txt")
    git(repo, "add", "-f", ".benchbook/config.toml")
    git(repo, "commit", "-q", "-m", "sneaky")
    sha = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(lead.replace("grep -qx ok value.txt", "grep -q ok value.txt"))  # the lead's, stale
    receipt = uuid.uuid4()
    for _ in range(2):  # the first run, then the same receipt again
        v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl", receipt_id=receipt)
        assert v.pin_stale and v.integrity.config_changed
        assert "the commit adds or changes .benchbook/config.toml" in render(v, rec)
    assert row(lead_lg, "experiments", rec.experiment_id)["metrics"]["checks_config_changed"] is True


def test_a_stale_piece_pin_names_the_piece_to_pin_again(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """Review of #35: check verify reads a piece's own pin before the project's, so pinning the project again left the
    stale piece pin in use; the command named is the one that renews the pin that ran."""
    from benchbook.checks.verify_requests import _result_line
    from benchbook.cli.check import render

    repo = make_pinned_repo(tmp_path / "repo")
    pin_from_config(lead_lg, repo, "media")
    bad = piece(repo, "bad", {"impl.txt": "no\n"})
    cfg = repo / ".benchbook" / "config.toml"
    cfg.write_text(cfg.read_text().replace("grep -qx ok value.txt", "true"))  # edited after the pin
    v, rec = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")
    assert v.pin_stale and v.base.pin_piece == "media"
    assert "run benchbook --agent lead check pin media" in render(v, rec)
    assert "(run benchbook --agent lead check pin media)" in _result_line(v, rec)
    assert rec.outcome is not None and "check pin media," in rec.outcome.reason
    pin_from_config(lead_lg, repo)  # the project's pin does not replace the piece's
    assert checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")[0].pin_stale
    new = pin_from_config(lead_lg, repo, "media")  # the command it names does
    v2, _ = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")
    assert not v2.pin_stale and v2.base.pin_id == new.id


def test_a_replayed_receipt_names_the_pin_it_ran_not_a_newer_one(tmp_path: Path, vtmp: Path,
                                                                   lead_lg: Ledger) -> None:
    """Review of #35: a receipt recorded under a stale project pin, replayed after a media pin was made, named the new
    media pin as stale and told the lead to pin media."""
    from benchbook.cli.check import render
    from benchbook.core.ids import short

    repo = make_pinned_repo(tmp_path / "repo")
    old = pin_from_config(lead_lg, repo)
    bad = piece(repo, "bad", {"impl.txt": "no\n"})
    cfg = repo / ".benchbook" / "config.toml"
    cfg.write_text(cfg.read_text().replace("grep -qx ok value.txt", "true"))  # edited after the pin
    receipt = uuid.uuid4()
    v, rec = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl", receipt_id=receipt)
    assert v.pin_stale and v.base.pin_id == old.id
    pin_from_config(lead_lg, repo, "media")  # a newer pin, for the piece
    v2, rec2 = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl", receipt_id=receipt)
    assert rec2.experiment_id == rec.experiment_id
    assert v2.base.pin_id == old.id and v2.base.pin_piece == "*" and v2.pin_stale
    text = render(v2, rec2)
    assert f"checks from pin {short('claim', old.id)};" in text and "check pin media" not in text


def test_a_pin_made_during_verify_does_not_clear_the_stale_one_that_ran(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of #35: verify chose its checks from one lookup of the pin and judged staleness from a second; the lead
    pinning again in between made the old checks' failure look current, and it was recorded as a discarded approach."""
    from benchbook.checks import verify as verify_mod

    repo = make_pinned_repo(tmp_path / "repo")
    pin_from_config(lead_lg, repo)
    bad = piece(repo, "bad", {"impl.txt": "no\n"})
    cfg = repo / ".benchbook" / "config.toml"
    cfg.write_text(cfg.read_text().replace("grep -qx ok value.txt", "true"))  # edited after the pin
    real = verify_mod.pinned
    calls: list[int] = []

    def then_repin(*a: Any, **k: Any) -> Any:
        found = real(*a, **k)
        if not calls:
            pin_from_config(lead_lg, repo)  # the lead pins the edited file while this verify starts
        calls.append(1)
        return found

    monkeypatch.setattr(verify_mod, "pinned", then_repin)
    v, rec = checks.verify(lead_lg, "media", bad, repo=repo, reported_by="impl")
    assert not v.all_passed and v.pin_stale and v.integrity.checks_changed
    assert rec.discarded_id is None


def test_the_pin_command_for_a_piece_runs_as_printed(tmp_path: Path, vtmp: Path, cli_env: dict[str, str],
                                                    lead_lg: Ledger) -> None:
    """Review of #35: -media is a valid piece name, and check pin -media failed as an unknown option."""
    import shlex

    from benchbook.checks.declarations import PIECE, pin_command

    assert PIECE.fullmatch("-media")
    assert pin_command("-media") == "benchbook --agent lead check pin -- -media"
    assert pin_command("a$b") == "benchbook --agent lead check pin 'a$b'"
    assert pin_command("media") == "benchbook --agent lead check pin media"
    repo = make_pinned_repo(tmp_path / "repo")
    assert run_cli(repo, cli_env, "init", "--project", f"t-{uuid.uuid4().hex[:10]}", "--pack", "code").returncode == 0
    r = run_cli(repo, cli_env, *shlex.split(pin_command("-media"))[1:])
    assert r.returncode == 0 and "piece -media" in r.stdout, r.stderr


def test_check_pin_without_an_agent_names_the_command(tmp_path: Path, vtmp: Path, cli_env: dict[str, str]) -> None:
    repo = make_pinned_repo(tmp_path / "repo")
    assert run_cli(repo, cli_env, "init", "--project", f"t-{uuid.uuid4().hex[:10]}", "--pack", "code").returncode == 0
    r = run_cli(repo, cli_env, "check", "pin")
    assert r.returncode == 1 and "benchbook --agent lead check pin" in r.stderr, r.stderr


def test_a_pin_by_the_implementer_is_ignored(tmp_path: Path, vtmp: Path, db_url: str, code_project: str,
                                             lead_lg: Ledger) -> None:
    repo = make_pinned_repo(tmp_path / "repo")
    impl = Ledger.open(project=code_project, agent="impl", database_url=db_url)
    pin_from_config(impl, repo, "media")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    with pytest.raises(BenchbookError, match="no checks pinned"):
        checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    lead_pin = pin_from_config(lead_lg, repo)  # the project's pin, by the lead, is used
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.base.pin_id == lead_pin.id


def test_a_committed_config_wins_over_a_pin(repo: Path, vtmp: Path, lead_lg: Ledger) -> None:
    declarations.pin_checks(lead_lg, None, declarations.parse_check_options(["broken=false"]), [])
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed and v.base.source == "merge-base" and [r.name for r in v.results] == ["unit", "value"]
    assert set(row(lead_lg, "experiments", rec.experiment_id)["metrics"]) == METRIC_KEYS


@pytest.mark.parametrize(("items", "message"), [(["unit"], "expected NAME=CMD"), (["a=x", "a=y"], "given twice"),
                                                (["bad name=x"], "a check name is")])
def test_bad_check_options(items: list[str], message: str) -> None:
    with pytest.raises(BenchbookError, match=message):
        declarations.parse_check_options(items)


def test_cli_init_pins_and_verify_needs_no_commit(tmp_path: Path, vtmp: Path, cli_env: dict[str, str]) -> None:
    repo = make_pinned_repo(tmp_path / "repo")
    (repo / ".git" / "info" / "exclude").write_text("")  # init adds it back
    pid = f"t-{uuid.uuid4().hex[:10]}"
    r = run_cli(repo, cli_env, "--json", "init", "--project", pid, "--pack", "code")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["excluded"] is True and out["pin"].startswith("c:")
    assert "/.benchbook/" in (repo / ".git" / "info" / "exclude").read_text()
    assert "[checks.unit]" in (repo / ".benchbook" / "config.toml").read_text()  # init kept the declarations
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    assert git(repo, "log", "--format=%H", "-1", "main") != sha and git(repo, "status", "--porcelain") == ""
    r = run_cli(repo, cli_env, "--agent", "lead", "--json", "check", "verify", "media", sha, "--reported-by", "impl")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["decision"] == "verified"
    r = run_cli(repo, cli_env, "--agent", "lead", "--json", "piece", "start", "other", "--paths", "value.txt",
                "--check", "value=grep -qx ok value.txt")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["pin"].startswith("c:")


# ------------------------------------------------------------------------------------------- verify worktree (T02)

ENV_CONFIG = """project = "ignored"

[checks.secret]
cmd = "grep -qx s3cret .env"

[guard]
base = "main"
"""


def make_env_repo(root: Path, verify: str) -> Path:
    r = make_repo(root, ENV_CONFIG + verify)
    (r / ".gitignore").write_text(".env\nprepared.txt\n")
    git(r, "add", ".gitignore")
    git(r, "commit", "-q", "-m", "ignore .env")
    (r / ".env").write_text("s3cret\n")
    return r


def test_verify_copies_declared_files_into_the_worktree(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    repo = make_env_repo(tmp_path / "repo", '\n[verify]\ncopy = [".env"]\nprepare = "touch prepared.txt"\n')
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed and v.run_status == "ok"
    m = row(lead_lg, "experiments", rec.experiment_id)["metrics"]
    assert m["prepared"] == {"copied": [".env"], "prepare": True} and "environment" not in m
    assert "s3cret" not in json.dumps(row(lead_lg, "experiments", rec.experiment_id), default=str)
    assert_clean(repo, vtmp)


@pytest.mark.parametrize(("own", "runs"), [
    (None, True),  # only the main worktree has the ignored file
    ("another\n", False),  # the linked worktree's own file is the one that is used
])
def test_verify_from_a_linked_worktree_copies_the_main_worktrees_files(tmp_path: Path, vtmp: Path, own: str | None,
                                                                       runs: bool) -> None:
    """A field case: a subagent in .claude/worktrees/agent-x reported done, and the re-run from there found no .env."""
    repo = make_env_repo(tmp_path / "repo", "")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    linked = tmp_path / "agent-x"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), sha)
    if own is not None:
        (linked / ".env").write_text(own)
    cfg = config.load(repo)
    done = rerun.Prepared()
    results, _ = rerun.run_checks(linked, sha, list(cfg.checks.values()), None, config.VerifyPrep(copy=(".env",)), done)
    assert done.error is None and done.copied == [".env"]
    assert [r.status for r in results] == ["ok" if runs else "fail"]


@pytest.mark.parametrize("config_is", ["a symlink out of the worktree", "a file", "a dangling symlink"])
def test_a_commit_cannot_lead_a_copied_file_astray(tmp_path: Path, vtmp: Path, config_is: str) -> None:
    """The main worktree's config/.env is copied for a commit whose `config` is no folder: nothing is written outside,
    and the failure is the preparation's, not a crash."""
    repo = make_env_repo(tmp_path / "repo", "")
    outside = tmp_path / "outside"
    outside.mkdir()
    linked = tmp_path / "agent-x"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), "main")
    if config_is == "a file":
        (linked / "config").write_text("x\n")
    else:
        (linked / "config").symlink_to(outside if "out of" in config_is else tmp_path / "nowhere")
    git(linked, "add", "config")
    git(linked, "commit", "-q", "-m", "config is no folder")
    (repo / "config").mkdir()
    (repo / "config" / ".env").write_text("SECRET=1\n")
    done = rerun.Prepared()
    rerun.run_checks(linked, git(linked, "rev-parse", "HEAD"), [], None, config.VerifyPrep(copy=("config/.env",)), done)
    assert done.error is not None and "config/.env" in done.error and done.copied == []
    assert list(outside.iterdir()) == [] and not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("layout", ["separate git dir, linked inside", "separate git dir, linked elsewhere",
                                    "bare repository named .git", "core.worktree"])
def test_only_a_real_main_worktree_is_copied_from(tmp_path: Path, vtmp: Path, layout: str) -> None:
    """The folder that holds the git directory is not always the main worktree: its .env is another project's."""
    source = make_env_repo(tmp_path / "source", "")
    sha = git(source, "rev-parse", "main")
    work, store = tmp_path / "work", tmp_path / "store"
    store.mkdir()
    (store / ".env").write_text("not this repository's\n")
    linked = tmp_path / "agent-x"
    if layout == "bare repository named .git":
        git(tmp_path, "clone", "-q", "--bare", str(source), str(store / ".git"))
        git(store / ".git", "worktree", "add", "-q", "--detach", str(linked), sha)
    else:
        git(tmp_path, "clone", "-q", "--separate-git-dir", str(store / "repo.git"), str(source), str(work))
        (work / ".env").write_text("the main worktree's\n")
        if layout == "core.worktree":
            git(work, "config", "core.worktree", str(work))
        elif "inside" in layout:
            linked = work / ".claude" / "worktrees" / "agent-x"
        git(work, "worktree", "add", "-q", "--detach", str(linked), sha)
    done = rerun.Prepared()
    show = config.CheckSpec("show", "cat .env; exit 1")
    results, _ = rerun.run_checks(linked, sha, [show], None, config.VerifyPrep(copy=(".env",)), done)
    if layout in ("separate git dir, linked inside", "core.worktree"):
        assert done.error is None and "the main worktree's" in results[0].tail
    else:  # nothing leads from the linked worktree to the main one, or there is none
        assert done.error is not None and ".env" in done.error and done.copied == []
        assert results[0].status == "not_run"


def test_the_main_worktree_is_found_from_a_git_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git exports GIT_DIR to a hook, and it overrides the folder git is asked in."""
    from benchbook.checks.gitrepo import main_checkout

    repo = make_env_repo(tmp_path / "repo", "")
    linked = tmp_path / "agent-x"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), "main")
    monkeypatch.setenv("GIT_DIR", str(repo / ".git" / "worktrees" / "agent-x"))
    assert main_checkout(linked) == repo.resolve()
    assert main_checkout(repo) is None


@pytest.mark.parametrize("rel", [".env", "loop/.env"])
def test_a_symlink_loop_as_the_copy_source_is_a_failed_preparation(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                                   rel: str) -> None:
    repo = make_env_repo(tmp_path / "repo", f"\n[verify]\ncopy = [{json.dumps(rel)}]\n")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    link = repo / rel.split("/")[0]
    link.unlink(missing_ok=True)
    link.symlink_to(link)
    linked = tmp_path / "agent-x"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), sha)
    v, rec = checks.verify(lead_lg, "media", sha, repo=linked, reported_by="impl")
    assert v.run_status == "error" and v.environment is not None and rel in v.environment and rec.relation is None


def test_a_copy_file_in_neither_worktree_names_both(tmp_path: Path, vtmp: Path) -> None:
    repo = make_env_repo(tmp_path / "repo", "")
    linked = tmp_path / "agent-x"
    git(repo, "worktree", "add", "-q", "--detach", str(linked), "main")
    done = rerun.Prepared()
    rerun.run_checks(linked, git(repo, "rev-parse", "main"), [], None, config.VerifyPrep(copy=("missing.env",)), done)
    assert done.error is not None and str(linked) in done.error and str(repo) in done.error


def test_without_copy_the_check_fails(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    repo = make_env_repo(tmp_path / "repo", "")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert [r.status for r in v.results] == ["fail"]


def test_each_run_of_the_checks_has_its_own_run_id(tmp_path: Path, vtmp: Path) -> None:
    """Field report 2026-12-19: re-runs of several pieces created and dropped one fixed temporary database name at
    once. BENCHBOOK_RUN_ID lets a repository name it per run: prepare and the checks of one run share it, and two runs
    (a commit's and its retry, or the merge-base's beside it) differ, whatever the caller's environment held."""
    seen = tmp_path / "ids"
    write = f'echo "$BENCHBOOK_RUN_ID" >> {shlex.quote(str(seen))}'
    repo = make_repo(tmp_path / "repo")
    sha = git(repo, "rev-parse", "main")
    specs = [config.CheckSpec("a", write), config.CheckSpec("b", write)]
    prep = config.VerifyPrep(prepare=write)
    for _ in range(2):
        results, _ = rerun.run_checks(repo, sha, specs, {**rerun.check_env(), "BENCHBOOK_RUN_ID": "outer"}, prep)
        assert [r.status for r in results] == ["ok", "ok"]
    ids = seen.read_text().split()
    assert len(ids) == 6 and all(re.fullmatch(r"[0-9a-f]{12}", i) for i in ids)
    assert len(set(ids[:3])) == 1 and len(set(ids[3:])) == 1 and ids[0] != ids[3]


@pytest.mark.parametrize(("verify", "error"), [
    ('copy = ["missing.env"]', "missing.env is not a regular file"),
    ('copy = ["impl.txt"]', "impl.txt is tracked"),
    ('prepare = "exit 3"', "exit 3"),
])
def test_a_failed_preparation_is_an_environment_failure(tmp_path: Path, vtmp: Path, lead_lg: Ledger, verify: str,
                                                        error: str) -> None:
    repo = make_env_repo(tmp_path / "repo", f"\n[verify]\n{verify}\n")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is not None and error in v.environment
    assert v.run_status == "error" and [r.status for r in v.results] == ["not_run"]
    assert rec.relation is None and rec.discarded_id is None and not links_to(lead_lg, rec.claim_id)
    assert row(lead_lg, "experiments", rec.experiment_id)["metrics"]["environment"] is True
    assert_clean(repo, vtmp)


def test_the_leads_line_says_which_preparation_step_failed(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """Field report 2026-12-19: a service the checks need (object storage) was down. A probe at the end of prepare
    makes that an environment failure, and the lead's line from the automatic re-run says it was prepare and how it
    exited, not only "environment failure". The probe names a relative path, so the reason stays short on every
    machine (macOS CI's temporary folders pushed an absolute one past the line's cut)."""
    from benchbook.checks.verify_requests import _result_line

    probe = "true && test -f storage-up || exit 7"
    repo = make_env_repo(tmp_path / "repo", f"\n[verify]\nprepare = {json.dumps(probe)}\n")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment == f"[verify] prepare ({probe}) exit 7" and rec.relation is None and rec.discarded_id is None
    assert f"environment failure ([verify] prepare ({probe}) exit 7)" in _result_line(v, rec)


def test_a_long_environment_reason_is_cut_in_the_middle(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """A long prepare command keeps its start and its end, where the exit code is, in the lead's line."""
    from benchbook.checks.verify_requests import _result_line

    repo = make_env_repo(tmp_path / "repo", '\n[verify]\nprepare = "exit 7"\n')
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    v.environment = f"[verify] prepare (uv sync --frozen && {'x' * 300}) exit 7"
    line = _result_line(v, rec)
    assert "environment failure ([verify] prepare (uv sync --frozen && x" in line and " ... " in line
    assert "x) exit 7)" in line and "x" * 300 not in line


def test_a_request_read_back_from_its_receipt_keeps_the_environment_reason(tmp_path: Path, vtmp: Path,
                                                                           lead_lg: Ledger) -> None:
    """Review of PR #74: the same request run again finds its attempt under the receipt and reads it back; the reason
    (prepare's command and exit, never its output) came back as "recorded as an environment failure"."""
    from benchbook.checks.verify_requests import _result_line

    probe = "test -f storage-up || exit 7"
    repo = make_env_repo(tmp_path / "repo", f"\n[verify]\nprepare = {json.dumps(probe)}\n")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    receipt = uuid.uuid4()
    first, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl", receipt_id=receipt)
    again, rec2 = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl", receipt_id=receipt)
    assert rec2.experiment_id == rec.experiment_id == receipt
    assert again.environment == first.environment == f"[verify] prepare ({probe}) exit 7"
    assert f"environment failure ([verify] prepare ({probe}) exit 7)" in _result_line(again, rec2)
    m = row(lead_lg, "experiments", receipt)["metrics"]
    assert m["environment"] is True and m["environment_reason"] == first.environment


@pytest.mark.parametrize(("table", "message"), [
    ({"copy": ["/etc/passwd"]}, "inside the repository"),
    ({"copy": ["../x"]}, "inside the repository"),
    ({"copy": ".env"}, "list of paths"),
    ({"prepare": ""}, "non-empty"),
    ({"prepare_timeout": 0}, "prepare_timeout"),
    ({"cpy": [".env"]}, "unknown key cpy"),
])
def test_bad_verify_tables(table: dict[str, Any], message: str) -> None:
    with pytest.raises(BenchbookError, match=message):
        config.parse_verify(table)


# ------------------------------------------------------------------------------------------- environment failures (T03)

def implementer_passed(lg: Ledger, piece_name: str, sha: str, names: list[str], repo: Path, *, agent: str = "impl",
                       run_by: str | None = None, definitions: dict[str, str] | None = None) -> None:
    """The implementer's own clean run of the commit passed these checks (check run in its checkout), under the
    definitions the checkout declares unless given."""
    defs = definitions if definitions is not None else {
        n: s.definition for n, s in config.load(repo).checks.items() if n in names}
    lg.as_agent(agent).record_experiment(
        {"piece": piece_name, "checks": names},
        {"checks_passed": len(names), "checks_total": len(names), "checks": dict.fromkeys(names, "ok"),
         "checks_declared": names, "failure_signature": None, "via": "check-run", "worktree_dirty": False,
         "check_definitions": defs, **({"run_by": run_by} if run_by else {})},
        code_ref=sha)


def test_a_check_failing_the_same_way_at_the_merge_base_is_the_environment(tmp_path: Path, vtmp: Path,
                                                                           lead_lg: Ledger) -> None:
    repo = make_env_repo(tmp_path / "repo", "")  # no copy: the clean worktree has no .env, at the base either
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    implementer_passed(lead_lg, "media", sha, ["secret"], repo)  # its checkout has the .env
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is not None and "secret fails the same way at the merge-base" in v.environment
    assert v.run_status == "error" and v.results[0].environment
    assert rec.relation is None and rec.discarded_id is None and not links_to(lead_lg, rec.claim_id)
    m = row(lead_lg, "experiments", rec.experiment_id)["metrics"]
    assert m["environment"] is True and m["baseline_signature"] == m["failure_signature"]
    from benchbook.cli.check import render
    assert "environment: secret fails the same way at the merge-base" in render(v, rec)


MISSING_PROGRAM = 'project = "x"\n\n[checks.unit]\ncmd = "benchbook-no-such-program -q"\n\n[guard]\nbase = "main"\n'


def test_a_check_whose_program_is_missing_here_is_the_environment(tmp_path: Path, vtmp: Path,
                                                                  lead_lg: Ledger) -> None:
    """Found in a clean Debian container (2026-12-07): init proposed python -m pytest where only python3 exists, and
    the re-run's exit 127 refuted a correct commit. A program missing from PATH is the machine's, not the piece's."""
    repo = make_repo(tmp_path / "repo", MISSING_PROGRAM)
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is not None and "not on this machine's PATH" in v.environment
    assert v.run_status == "error" and rec.relation is None and rec.discarded_id is None


@pytest.mark.parametrize("python", ["python3", "python3.12", "python"])
def test_a_python_without_pytest_is_the_environment(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                     monkeypatch: pytest.MonkeyPatch, python: str) -> None:
    """/code-review of PR #67: init proposes python3 -m pytest without a pyproject.toml, and where that python has no
    pytest every re-run exited 1 with "No module named pytest" and refuted a correct commit. The python here is a
    stand-in that has no pytest, printing Python's own message."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / python).write_text('#!/bin/sh\necho "$0: No module named $2" >&2\nexit 1\n')
    (bin_dir / python).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    repo = make_repo(tmp_path / "repo", MISSING_PROGRAM.replace("benchbook-no-such-program", f"{python} -m pytest"))
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is not None and "lacks the module it runs" in v.environment
    assert v.run_status == "error" and rec.relation is None


def test_a_module_the_repository_is_to_provide_stays_the_pieces(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """The fourth review of PR #67: python3 -m bb_review_piece_tests failed at the merge-base and at the commit with
    "No module named bb_review_piece_tests", and the commit was not refuted, though committing the module made the
    check pass. Only pytest, the runner init proposes, is the machine's to provide."""
    repo = make_repo(tmp_path / "repo", MISSING_PROGRAM.replace("benchbook-no-such-program -q",
                                                                "python3 -m bb_review_piece_tests -q"))
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes"
    done = piece(repo, "done", {"bb_review_piece_tests.py": ""})
    v, rec = checks.verify(lead_lg, "media", done, repo=repo, reported_by="impl")
    assert v.all_passed and rec.relation == "supports"


@pytest.mark.parametrize("cmd", ["bash scripts/check_feature.sh", "cd sub && ./run.sh", "sh -c ./x",
                                 "cd . && benchbook-no-such-program -q", "command bash scripts/check_feature.sh",
                                 "exec bash scripts/check_feature.sh", "eval bash scripts/check_feature.sh",
                                 ". scripts/check_feature.sh", "time bash scripts/check_feature.sh",
                                 "command benchbook-no-such-program -q", "exec benchbook-no-such-program -q",
                                 "FOO=1 command bash scripts/check_feature.sh",
                                 # the third review of PR #67: a PATH the command sets looks in the repository
                                 "PATH=./bin benchbook-no-such-program -q"])
def test_a_wrapped_or_compound_missing_program_stays_the_pieces(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                                cmd: str) -> None:
    """The review's cases (2026-12-07): bash exists and exits 127 for the script the piece did not add; a compound
    command can hide which part is missing; a builtin or keyword in front (command, exec, eval, source, time) is not
    on PATH either, but the program that did not start is another word, and may be the piece's to add. Only the
    shell's "<first word>: not found" counts. The re-run refutes.

    A word that this machine's /bin/sh lacks (source, builtin in dash) is reported as not found and is the
    environment's: the check cannot pass here, whatever the piece did."""
    repo = make_repo(tmp_path / "repo", MISSING_PROGRAM.replace("benchbook-no-such-program -q", cmd))
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes"


def test_a_missing_program_named_by_a_path_stays_the_pieces(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """./scripts/test.sh may be what the piece was to add: exit 127 there still refutes."""
    repo = make_repo(tmp_path / "repo", MISSING_PROGRAM.replace("benchbook-no-such-program", "./scripts/test.sh"))
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes"


def test_failing_at_the_merge_base_without_a_pass_elsewhere_still_refutes(tmp_path: Path, vtmp: Path,
                                                                         lead_lg: Ledger) -> None:
    """The piece's goal fails at the base by design: a commit that leaves it failing is a false completion, unless
    the implementer's own run of the commit passed it (which points at the clean worktree's environment)."""
    repo = make_env_repo(tmp_path / "repo", "")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes" and rec.discarded_id is not None


def test_a_check_that_passes_at_the_merge_base_still_refutes(repo: Path, vtmp: Path, lead_lg: Ledger) -> None:
    sha = piece(repo, "bad", {"value.txt": "no\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes" and rec.discarded_id is not None


def test_a_test_left_failing_while_others_pass_is_the_pieces(repo: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """The base's test_fixed fails before the fix as well; test_extra passes, so the suite runs: a refutation."""
    sha = piece(repo, "bad", {"impl.txt": "no\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.environment is None and not v.results[0].environment and rec.relation == "refutes"


LOGO = "src/logo.tsx(1,20): error TS2307: Cannot find module './logo.png' or its corresponding type declarations."


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Put an npx and an npm on PATH that print output, and more when broken.txt is there, and fail if they printed."""
    def fake(output: list[str], broken: str = "") -> None:
        (tmp_path / "bin").mkdir()
        for name in ("npx", "npm"):
            f = tmp_path / "bin" / name
            f.write_text('#!/bin/sh\n[ "$*" != "run lint" ] || exit 0\nr=0\n'
                         + (f"printf '%s\\n' {shlex.join(output)}; r=2\n" if output else "")
                         + f"[ ! -f broken.txt ] || {{ echo {shlex.quote(broken)}; r=2; }}\nexit $r\n")
            f.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    return fake


def tsc_check(cmd: str) -> str:
    return f'project = "x"\n\n[checks.lint]\ncmd = {json.dumps(cmd)}\n\n[guard]\nbase = "main"\n'


def asset_repo(root: Path, cmd: str) -> Path:
    repo = make_repo(root, tsc_check(cmd))
    for name in ("src/logo.png", "src/logo.tsx", "app/(auth)/logo.tsx", "a.module.css", "button.css",
                 "public/hero.png"):
        (repo / name).parent.mkdir(exist_ok=True, parents=True)
        (repo / name).write_text("x")
        git(repo, "add", name)
    (repo / "tsconfig.json").write_text('{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}')
    git(repo, "add", "tsconfig.json")
    git(repo, "commit", "-q", "-m", "assets")
    return repo


@pytest.mark.parametrize(("output", "changed", "environment"), [
    ([LOGO], "src/upload.ts", True),  # the field case: next-env.d.ts is ignored, so the clean worktree lacks it
    (["> web@1.0.0 lint", "> eslint .", "src/upload.ts", "  1:1  warning  Unexpected any  no-any",
      "✖ 1 problem (0 errors, 1 warning)", "> web@1.0.0 typecheck", "> tsc --noEmit", LOGO], "src/upload.ts", True),
    ([LOGO.replace("src/", "app/(auth)/").replace("./", "@/")], "src/upload.ts", True),  # a route group, an alias
    ([LOGO.replace("logo.png", "../a.module.css")], "src/upload.ts", True),
    ([LOGO.replace("./logo.png", "../button.css")], "src/upload.ts", False),  # perhaps button.css.ts, for the piece
    ([LOGO.replace("./", "@/").replace("logo.png", "hero.png")], "src/upload.ts", False),  # public/hero.png is another
    ([LOGO.replace("./", "missing-package/")], "src/upload.ts", False),  # a package, not src/logo.png
    (["[typecheck] " + LOGO], "src/logo.tsx", False),  # a runner's label
    ([LOGO, "> prettier -l src; tsc --noEmit"], "src/upload.ts", False),  # prettier may have failed as well
    ([LOGO], "src/logo.tsx", False),  # the piece's own file: what it may have had to fix
    ([LOGO.replace("src/", "")], "src/logo.tsx", False),  # the same, with tsc running in src/
    ([LOGO], "src/logo.png", False),
    ([LOGO], "packages/typescript-config/base.json", False),  # decides what an import finds
    ([LOGO], "src/images.d.ts", False),
    ([LOGO.replace("logo.png", "new.png")], "src/upload.ts", False),  # the file itself is missing: perhaps the goal
    ([LOGO.replace("logo.png", "api")], "src/upload.ts", False),  # a module is work to do, whoever imports it
    (["src/a.ts(1,1): error TS2307: Cannot find module 'lodash' or its corresponding type declarations."],
     "src/upload.ts", False),
    # whatever else failed in the same check is the piece's, in a form tsc's signature reads or not
    ([LOGO, "src/z.ts(1,1): error TS2339: Property 'f' does not exist on type 'S'."], "src/s.ts", False),
    ([LOGO, "app/(auth)/page.tsx(3,1): error TS2339: Property 'f' does not exist on type 'S'."], "src/s.ts", False),
    ([LOGO, "web:typecheck: src/a.ts:3:1 - error TS2339: Property 'f' does not exist."], "src/s.ts", False),
    ([LOGO, "error: missing translation key 'upload.title' (en)"], "locales/en.json", False),
    (["src/upload.ts", "  1:1  error  Unexpected any", LOGO], "src/s.ts", False),
    (["[warn] src/upload.ts", LOGO], "src/s.ts", False),
    (["error TS5023: Unknown compiler option 'x'."], "src/upload.ts", False),
])
def test_missing_type_declarations_are_the_environments(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                       tools: Callable[..., None], output: list[str], changed: str,
                                                       environment: bool) -> None:
    """No implementer run on record: the check fails the same way at the merge-base in every case."""
    tools(output)
    repo = asset_repo(tmp_path / "repo", "npm run lint && npm run typecheck" if "> tsc --noEmit" in output else
                      "npx tsc")
    sha = piece(repo, "p", {changed: "export {}\n"})
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    if environment:
        assert v.environment is not None and "in files the piece did not change" in v.environment
        assert v.run_status == "error" and rec.relation is None and rec.discarded_id is None
    else:
        assert v.environment is None and rec.relation == "refutes" and rec.discarded_id is not None


@pytest.mark.parametrize("cmd", [
    "cmp -s schema.txt generated.txt; npx tsc",  # a step that fails without a word, before or beside tsc
    "r=0; cmp -s schema.txt generated.txt || r=1; npx tsc || r=1; exit $r",
    "npx tsc | cat; false",
    "npm run typecheck",  # its script is not in the output, so nothing says what it ran
    "npm run typecheck --workspaces && npx tsc",
])
def test_another_step_may_have_failed_as_well(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                              tools: Callable[..., None], cmd: str) -> None:
    tools([LOGO])
    repo = asset_repo(tmp_path / "repo", cmd)
    v, rec = checks.verify(lead_lg, "media", piece(repo, "p", {"src/s.ts": "x\n"}), repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes"


@pytest.mark.parametrize(("always", "broken"), [
    ([], LOGO),
    ([LOGO], LOGO.replace("(1,20)", "(2,20)")),  # the signature, code and file, is the same
    ([LOGO], LOGO.replace("src/", "app/(auth)/").replace("./", "@/")),
])
def test_type_errors_the_merge_base_does_not_have_are_the_pieces(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                                tools: Callable[..., None], always: list[str],
                                                                broken: str) -> None:
    tools(always, broken)
    repo = asset_repo(tmp_path / "repo", "npx tsc")
    v, rec = checks.verify(lead_lg, "media", piece(repo, "p", {"broken.txt": "x\n"}), repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes"


def test_a_log_too_long_to_read_whole_excuses_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.checks import baseline, signature

    log = tmp_path / "log"
    log.write_text(f"> web@1.0.0 typecheck {tmp_path}\n{LOGO}\nDone in 1.2s\n")
    assert signature.whole_output(log, tmp_path) == tuple(sorted(("> web@1.0.0 typecheck .", LOGO, "Done in <time>")))
    monkeypatch.setattr(signature, "MAX_LOG_BYTES", 70)
    r = rerun.CheckResult("lint", "fail", tsc_output=signature.whole_output(log, tmp_path))
    assert r.tsc_output == () and not baseline.lacks_only_declarations(r, "npx tsc", ["src/s.ts"], ["src/logo.png"],
                                                                            lambda path: None)


NEXT = '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}'


@pytest.mark.parametrize(("cmd", "asset", "configs", "environment"), [
    ("npx tsc --noEmit", "@/logo.png", {"web/tsconfig.json": NEXT}, True),
    ("npx tsc", "@/logo.png", {"tsconfig.json": NEXT.replace("./src", "./web/src")}, True),  # tsc looks upwards
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": '{// "x"\n"compilerOptions": {"baseUrl": "src", /* , */ "paths":'
                               ' {"@/*": ["./*",],},}}'}, True),
    ("npx tsc", "logo.png", {"web/tsconfig.json": NEXT.replace("@/*", "logo.png").replace("*", "logo.png")}, True),
    ("npx tsc", "missing-package/logo.png", {"web/tsconfig.json": NEXT}, False),
    ("npx tsc", "@/logo.png", {}, False),
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": "{}", "tsconfig.json": NEXT.replace("./src", "./web/src")}, False),
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": NEXT.replace("./src", "./app")}, False),
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": NEXT.replace('"@/*"', '"@/*": ["./src/*"], "@/logo*"')
                               .replace('["./src/*"]}', '["./app/*"]}')}, False),  # the longest pattern only
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": NEXT.replace("{", '{"extends": "x", ', 1)}, False),  # its baseUrl?
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": chr(0xFEFF) + NEXT}, True),
    ("pnpm exec tsc --noEmit --pretty false -p .", "@/logo.png", {"web/tsconfig.json": NEXT}, True),
    ("npx tsc -p tsconfig.build.json", "@/logo.png", {"web/tsconfig.json": NEXT}, False),
    ('npx tsc "-p" other', "@/logo.png", {"web/tsconfig.json": NEXT}, False),
    ("npx tsc $TSC_ARGS", "@/logo.png", {"web/tsconfig.json": NEXT}, False),
    ("npx tsc src/logo", "@/logo.png", {"web/tsconfig.json": NEXT}, False),
    ("npx tsc", "@/logo.png", {"web/tsconfig.json": "[not json"}, False),
])
def test_an_import_that_is_not_relative_needs_its_alias(cmd: str, asset: str, configs: dict[str, str],
                                                        environment: bool) -> None:
    """missing-package/logo.png was read as the src/logo.png that the repository happens to have."""
    from benchbook.checks import baseline

    r = rerun.CheckResult("lint", "fail", tsc_output=(LOGO.replace("./logo.png", asset),))
    tracked = {"web/src/logo.tsx", "web/src/logo.png", *configs}
    assert baseline.lacks_only_declarations(r, cmd, ["web/src/s.ts"], tracked, configs.get) is environment


def test_the_merge_base_runs_fresh_for_each_environment_failure(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_env_repo(tmp_path / "repo", "")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    calls: list[str] = []
    real = rerun.run_checks

    def counting(repo: Path, commit: str, *a: Any, **kw: Any) -> Any:
        calls.append(commit)
        return real(repo, commit, *a, **kw)

    monkeypatch.setattr(rerun, "run_checks", counting)
    one = piece(repo, "one", {"impl.txt": "fixed\n"})
    two = piece(repo, "two", {"impl.txt": "fixed too\n"})
    implementer_passed(lead_lg, "media", one, ["secret"], repo)
    implementer_passed(lead_lg, "other", two, ["secret"], repo)
    checks.verify(lead_lg, "media", one, repo=repo, reported_by="impl")
    v, _ = checks.verify(lead_lg, "other", two, repo=repo, reported_by="impl")
    base = git(repo, "rev-parse", "main")
    assert calls == [one, base, two, base] and v.environment is not None


def service_repo(root: Path, flag: Path, extra: str = "") -> Path:
    """One check that needs a service (FLAG exists) and, with extra, more."""
    cmd = f"test -f {shlex.quote(str(flag))}" + extra
    return make_repo(root, f'project = "ignored"\n\n[checks.service]\ncmd = {json.dumps(cmd)}\n\n'
                           '[guard]\nbase = "main"\n')


def test_a_merge_base_failure_from_before_the_environment_recovered_is_not_reused(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    """The service is down: piece one fails at the commit and at the merge-base (an environment failure).
    The service comes back, and piece two breaks the check for real: the merge-base passes now, so it refutes."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    flag = tmp_path / "service-up"
    repo = service_repo(tmp_path / "repo", flag, " && test ! -f broken.txt")
    one = piece(repo, "one", {"impl.txt": "fixed\n"})
    implementer_passed(lead_lg, "one", one, ["service"], repo)
    v, _ = checks.verify(lead_lg, "one", one, repo=repo, reported_by="impl")
    assert v.environment is not None
    flag.write_text("")
    two = piece(repo, "two", {"broken.txt": "x\n"})
    implementer_passed(lead_lg, "two", two, ["service"], repo)  # what the implementer says it saw
    v, rec = checks.verify(lead_lg, "two", two, repo=repo, reported_by="impl")
    assert v.environment is None and rec.relation == "refutes" and rec.discarded_id is not None
    assert [link["relation"] for link in links_to(lead_lg, rec.claim_id)] == ["refutes"]


@pytest.mark.parametrize(("who", "environment"), [
    ({"agent": "bystander"}, False),  # someone else's pass is not the implementer's
    ({"definitions": {"secret": "0" * 16}}, False),  # a pass of another command under the same name
    ({"definitions": {}}, False),  # a pass that does not say what ran
    ({"agent": "hook@host", "run_by": "impl"}, True),  # the Bash hook's record of the implementer's own run
])
def test_only_the_implementers_pass_of_the_same_definition_makes_an_environment_failure(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, who: dict[str, Any], environment: bool) -> None:
    repo = make_env_repo(tmp_path / "repo", "")
    sha = piece(repo, "good", {"impl.txt": "fixed\n"})
    implementer_passed(lead_lg, "media", sha, ["secret"], repo, **who)
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert (v.environment is not None) is environment
    assert rec.relation == (None if environment else "refutes")


def test_a_retried_request_finishes_from_the_attempt_it_recorded(tmp_path: Path, vtmp: Path,
                                                                 lead_lg: Ledger) -> None:
    """The first run failed and was recorded under the request's receipt; the retry would pass (the service came
    back). The retry links and reports the stored failure, never its own run."""
    from benchbook.checks.verify_requests import _result_line

    flag = tmp_path / "service-up"
    repo = service_repo(tmp_path / "repo", flag)
    sha = piece(repo, "flaky", {"impl.txt": "fixed\n"})
    receipt = uuid.uuid4()
    v, first = checks.verify(lead_lg, "flaky", sha, repo=repo, reported_by="impl", receipt_id=receipt)
    assert first.experiment_id == receipt and first.relation == "refutes" and not v.all_passed
    flag.write_text("")
    v, again = checks.verify(lead_lg, "flaky", sha, repo=repo, reported_by="impl", receipt_id=receipt)
    assert again.experiment_id == receipt and again.claim_id == first.claim_id and again.relation == "refutes"
    assert [r.status for r in v.results] == ["fail"] and not v.all_passed
    assert [link["relation"] for link in links_to(lead_lg, first.claim_id)] == ["refutes"]
    assert again.discarded_id == first.discarded_id
    assert "re-run failed" in _result_line(v, again)
    assert row(lead_lg, "experiments", receipt)["metrics"]["checks"] == {"service": "fail"}



def test_guard_compares_junit_counts_in_the_current_environment(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.conftest import CONFIG

    repo = make_repo(tmp_path / "repo", CONFIG)
    tests = repo / "tests"
    (tests / "test_optional.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "if os.getenv('BENCHBOOK_TEST_EXTRA') and not Path('disable-optional').exists():\n"
        "    def test_optional():\n        assert True\n",
        encoding="utf-8",
    )
    git(repo, "add", "tests/test_optional.py")
    git(repo, "commit", "-m", "Add an environment-dependent test")
    added = {"impl.txt": "fixed\n", "tests/test_notes.py": "# a guarded addition\n"}
    first = piece(repo, "first", added)
    monkeypatch.delenv("BENCHBOOK_TEST_EXTRA", raising=False)
    before, _ = checks.verify(lead_lg, "first", first, repo=repo, reported_by="impl")
    assert before.integrity.tests_before == before.integrity.tests_after == 2

    monkeypatch.setenv("BENCHBOOK_TEST_EXTRA", "1")
    second = piece(repo, "second", {**added, "disable-optional": ""})
    after, rec = checks.verify(lead_lg, "second", second, repo=repo, reported_by="impl")
    assert after.integrity.tests_before == 3 and after.integrity.tests_after == 2
    assert after.integrity.fewer_tests_in == ["unit"]
    assert rec.outcome is not None and rec.outcome.person


def test_a_piece_line_in_a_findings_description_is_not_the_reported_piece(tmp_path: Path) -> None:
    """Review of PR #74: the re-run hook read every piece: line of the report, so one indented into a finding's
    description beside the real footer made two names and no automatic re-run. It reads the footer by the rule
    findings.parse ends an out-of-scope section with (findings.footer_pieces)."""
    from benchbook.checks.verify_requests import reported_target

    repo = make_repo(tmp_path / "repo")
    sha = piece(repo, "real-piece", {"impl.txt": "fixed\n"})
    report = (f"Done.\n\n## 범위 밖\n- `src/a.py`의 timeout 무시\n  piece: stale-piece 에서 옮겨 온 코드\n"
              f"  piece: stale-piece\n- `src/b.py` 캐시 누락\npiece: real-piece\nDONE {sha}\n")
    assert reported_target(repo, report) == (sha, "real-piece")
    fenced = f"```\npiece: example\n```\npiece: real-piece\nDONE {sha}\n"  # an example in a code block is not one
    assert reported_target(repo, fenced) == (sha, "real-piece")
    assert reported_target(repo, f"  piece: real-piece\nDONE {sha}\n") == (sha, "real-piece")  # no list: as before


def test_the_footers_approach_names_the_reruns_attempt(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Usage check 2026-12-19 §1.7: all 26 discarded approaches of a delegated run read "(no approach named)": the hook
    re-runs the DONE report, so the implementer had nowhere to name one. The footer's `approach:` line is read as the
    `piece:` line is and recorded as the re-run's config.approach."""
    from benchbook.checks import verify_requests
    from benchbook.checks.verify_requests import reported_approach

    report = ("Done.\n\n## 범위 밖\n- `src/a.py` 누락\n  approach: not-this-one\napproach: cache-first\npiece: media\n"
              "DONE abc1234\n")
    assert reported_approach(report) == "cache-first"
    assert reported_approach("approach: two words\nDONE abc1234\n") is None
    assert reported_approach("approach: a\napproach: b\nDONE abc1234\n") is None  # two names: neither
    repo = make_repo(tmp_path / "repo", '[checks.unit]\ncmd = "false"\n[guard]\nbase = "main"\n')
    sha = piece(repo, "media", {"impl.txt": "fixed\n"})
    data = {"piece": "media", "commit": sha, "agent_type": "impl", "repo": str(repo), "session_id": "session",
            "report_sha256": "a" * 64, "approach": "cache-first"}
    monkeypatch.setenv("BENCHBOOK_AGENT", lead_lg.agent)
    spool = tmp_path / "spool"
    spool.mkdir()
    verify_requests.process(data, lead_lg.project_id, uuid.uuid4(), spool)
    rows = lead_lg.sql_internal("SELECT config FROM benchbook.experiments WHERE project_id = %s", (lead_lg.project_id,))
    assert rows and all(r["config"]["approach"] == "cache-first" for r in rows)
    [claim] = lead_lg.sql_internal("SELECT tags, payload FROM benchbook.claims WHERE project_id = %s"
                                   " AND 'discarded' = ANY(tags)", (lead_lg.project_id,))
    assert "approach:cache-first" in claim["tags"] and claim["payload"]["approach"] == "cache-first"


def test_a_later_report_naming_another_approach_runs_again(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of PR #75 (P2): the shared result of a commit's run was reused for a later report of the same agent and
    commit that named an approach, so its attempt and discarded claim kept no name. A report naming another approach
    runs again; the same report from its two hooks still runs once."""
    from benchbook.checks import verify_requests

    repo = make_repo(tmp_path / "repo", '[checks.unit]\ncmd = "false"\n[guard]\nbase = "main"\n')
    sha = piece(repo, "media", {"impl.txt": "fixed\n"})
    monkeypatch.setenv("BENCHBOOK_AGENT", lead_lg.agent)
    spool = tmp_path / "spool"
    spool.mkdir()
    base = {"piece": "media", "commit": sha, "agent_type": "impl", "repo": str(repo), "session_id": "session"}

    def approaches() -> list[str | None]:
        rows = lead_lg.sql_internal("SELECT config FROM benchbook.experiments WHERE project_id = %s ORDER BY"
                                    " created_at, id", (lead_lg.project_id,))
        return [r["config"].get("approach") for r in rows]

    def discarded() -> set[str | None]:
        return {r["payload"].get("approach") for r in lead_lg.sql_internal(
            "SELECT payload FROM benchbook.claims WHERE project_id = %s AND 'discarded' = ANY(tags)",
            (lead_lg.project_id,))}

    verify_requests.process({**base, "report_sha256": "a" * 64}, lead_lg.project_id, uuid.uuid4(), spool)
    assert set(approaches()) == {None}
    named = {**base, "report_sha256": "b" * 64, "approach": "cache-first"}
    verify_requests.process(named, lead_lg.project_id, uuid.uuid4(), spool)  # none, then a name
    assert "cache-first" in approaches() and "cache-first" in discarded()
    runs = len(approaches())
    verify_requests.process(named, lead_lg.project_id, uuid.uuid4(), spool)  # the same report from its other hook
    assert len(approaches()) == runs
    verify_requests.process({**named, "report_sha256": "c" * 64, "approach": "retry-loop"}, lead_lg.project_id,
                            uuid.uuid4(), spool)  # one name, then another
    assert "retry-loop" in approaches() and discarded() == {None, "cache-first", "retry-loop"}


def test_verify_requests_retry_and_reuse_only_the_same_environment_failure(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, monkeypatch: pytest.MonkeyPatch) -> None:
    from benchbook.checks import verify_requests
    from benchbook.hooks import session_notes, spooler

    flag = tmp_path / "service-up"
    prepare = json.dumps(f"test -f {shlex.quote(str(flag))}")
    repo = make_repo(tmp_path / "repo", '[checks.unit]\ncmd = "true"\n[guard]\nbase = "main"\n'
                     f'[verify]\nprepare = {prepare}\n')
    sha = piece(repo, "media", {"impl.txt": "fixed\n"})
    data = {"piece": "media", "commit": sha, "agent_type": "impl", "repo": str(repo), "session_id": "session",
            "report_sha256": "a" * 64}
    monkeypatch.setenv("BENCHBOOK_AGENT", lead_lg.agent)
    spool = tmp_path / "spool"
    spool.mkdir()
    project = lead_lg.project_id
    verify_requests.process(data, project, uuid.uuid4(), spool)
    assert "environment failure" in session_notes.deliver("session")

    flag.touch()
    verify_requests.process(data, project, uuid.uuid4(), spool)
    assert session_notes.deliver("session") == ""
    receipt = uuid.uuid4()
    report = {**data, "report_sha256": "b" * 64}
    write_info = spooler._write_info

    with monkeypatch.context() as fault:
        def fail_result(path: Path, *args: Any, **kwargs: Any) -> None:
            if path.parent.name == "verify-results":
                raise OSError("cannot write result")
            write_info(path, *args, **kwargs)

        fault.setattr(spooler, "_write_info", fail_result)
        with pytest.raises(OSError, match="cannot write result"):
            verify_requests.process(report, project, receipt, spool)
    flag.unlink()
    verify_requests.process(report, project, receipt, spool)
    note = session_notes.deliver("session")
    assert "re-run passed" in note and "checked: re-run" in note
    attempts = lead_lg.sql_internal("SELECT id FROM benchbook.experiments WHERE project_id=%s", (project,))
    assert len(attempts) == 2




def flaky_repo(root: Path, marker: Path, second: str = "exit 0") -> Path:
    """One check that fails the first time it runs and then runs SECOND (MARKER remembers the first run)."""
    m = shlex.quote(str(marker))
    cmd = f"sh -c 'if test -e {m}; then {second}; else touch {m}; echo first-run; exit 1; fi'"
    return make_repo(root, f'project = "ignored"\n\n[checks.flaky]\ncmd = {json.dumps(cmd)}\n\n'
                           '[guard]\nbase = "main"\n')


def attempts_of(lg: Ledger, sha: str) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT id, metrics FROM benchbook.experiments WHERE project_id = %s AND code_ref = %s"
                           " ORDER BY created_at, id", (lg.project_id, sha))


def discarded_claims(lg: Ledger) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT id FROM benchbook.claims WHERE project_id = %s AND 'discarded' = ANY(tags)",
                           (lg.project_id,))


def test_a_failed_automatic_re_run_that_passes_on_a_retry_is_inconclusive_and_no_dead_end(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """Third boundary pilot: two re-runs failed once on socket timing tests outside the pieces, and became
    refutations and discarded approaches that the lead's own passing check verify could not undo."""
    from benchbook.checks.verify_requests import _result_line
    from benchbook.hooks import merge_gate

    repo = flaky_repo(tmp_path / "repo", tmp_path / "ran-once")
    sha = piece(repo, "p", {"impl.txt": "fixed\n"})
    receipt = uuid.uuid4()
    v, rec = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert v.all_passed and v.retry == checks.RETRY_PASSED and v.retry_of is not None
    assert rec.experiment_id == receipt and v.retry_of == uuid.uuid5(receipt, "first run")
    assert rec.outcome is not None and rec.outcome.decision == "inconclusive", rec.outcome
    assert [link["relation"] for link in links_to(lead_lg, rec.claim_id)] == ["refutes", "supports"]
    assert row(lead_lg, "experiments", v.retry_of)["metrics"]["retry"] == checks.RETRYING
    assert rec.discarded_id is None and not discarded_claims(lead_lg)
    line = _result_line(v, rec, None, lead_lg.role)
    assert "then passed on a retry" in line and "attempts disagree" in line and "failed run e:" in line
    assert not merge_gate.clean(line)
    # A second try of the same request finishes from the stored retry and still names the failed run.
    v_again, again = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert again.experiment_id == receipt and v_again.retry_of == v.retry_of
    assert "failed run e:" in _result_line(v_again, again, None, lead_lg.role)
    assert len(attempts_of(lead_lg, sha)) == 2
    # The lead finds the failed run broken, invalidates it, and its own re-run decides.
    lead_lg.decide(v.retry_of, "invalidated", "human", "flaky check outside the piece")
    _, mine = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl")
    assert mine.outcome is not None and mine.outcome.decision == "verified", mine.outcome


@pytest.mark.parametrize(("second", "retry", "dead_end"), [
    ("echo first-run; exit 1", checks.RETRY_FAILED, True),  # the same failure twice: a dead end
    ("echo other; exit 2", checks.RETRY_FAILED_OTHER, False),  # failed differently: neither failure repeated
])
def test_a_retry_that_fails_too(tmp_path: Path, vtmp: Path, lead_lg: Ledger, second: str, retry: str,
                                dead_end: bool) -> None:
    from benchbook.checks.verify_requests import _result_line

    repo = flaky_repo(tmp_path / "repo", tmp_path / "ran-once", second)
    sha = piece(repo, "p", {"impl.txt": "fixed\n"})
    v, rec = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=uuid.uuid4())
    assert not v.all_passed and v.retry == retry and v.retry_of is not None
    assert [link["relation"] for link in links_to(lead_lg, rec.claim_id)] == ["refutes", "refutes"]
    assert (rec.discarded_id is not None) is dead_end and bool(discarded_claims(lead_lg)) is dead_end
    assert rec.outcome is not None and rec.outcome.decision is None
    line = _result_line(v, rec, None, lead_lg.role)
    assert "and again on a retry" in line and ("with a different failure" in line) is (not dead_end)
    assert "; runs e:" in line


def test_an_interrupted_retry_is_run_again_by_the_next_try(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """The failed first run is recorded before its retry runs, under an id the next try of the request finds."""
    repo = flaky_repo(tmp_path / "repo", tmp_path / "ran-once")
    sha = piece(repo, "p", {"impl.txt": "fixed\n"})
    receipt, real, calls = uuid.uuid4(), rerun.run_checks, []

    def stopped_on_the_retry(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        results, interrupted = real(*args, **kwargs)
        return (results, KeyboardInterrupt()) if len(calls) == 2 else (results, interrupted)

    monkeypatch.setattr(rerun, "run_checks", stopped_on_the_retry)
    with pytest.raises(KeyboardInterrupt):
        checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert not discarded_claims(lead_lg) and len(attempts_of(lead_lg, sha)) == 1
    monkeypatch.setattr(rerun, "run_checks", real)
    v, rec = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert v.retry == checks.RETRY_PASSED and rec.experiment_id == receipt
    assert len(attempts_of(lead_lg, sha)) == 2  # the first run was not run again


@pytest.mark.parametrize("initial", ["completed", "interrupted", "legacy"])
def test_a_retry_that_could_not_run_leaves_the_failure_as_it_was(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, monkeypatch: pytest.MonkeyPatch,
        initial: str) -> None:
    repo = flaky_repo(tmp_path / "repo", tmp_path / "ran-once")
    sha = piece(repo, "p", {"impl.txt": "fixed\n"})
    receipt, real, calls = uuid.uuid4(), rerun.run_checks, []

    def no_retry(repo: Path, commit: str, specs: Any, env: Any, prep: Any, prepared: rerun.Prepared) -> Any:
        calls.append(1)
        if len(calls) == 2:  # the retry's prepare step failed: nothing ran
            prepared.error = "preparation unavailable"
            return [rerun.CheckResult(s.name, "not_run") for s in specs], None
        return real(repo, commit, specs, env, prep, prepared)

    monkeypatch.setattr(rerun, "run_checks", no_retry)
    if initial == "interrupted":
        def crash(*args: Any) -> None:
            raise KeyboardInterrupt()

        with monkeypatch.context() as patch:
            patch.setattr(checks, "_discard", crash)
            with pytest.raises(KeyboardInterrupt):
                checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
        assert not discarded_claims(lead_lg)
    elif initial == "legacy":
        record = checks._record

        def record_legacy(lg: Ledger, run: checks.Verification, *args: Any, **kwargs: Any) -> checks.Recorded | None:
            if run.retry != checks.RETRY_UNAVAILABLE:
                return record(lg, run, *args, **kwargs)
            return None

        with monkeypatch.context() as patch:
            patch.setattr(checks, "_record", record_legacy)
            checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    else:
        checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    v, rec = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert len(calls) == 2
    assert not v.all_passed and v.retry == checks.RETRYING and rec.discarded_id is not None
    assert rec.experiment_id == uuid.uuid5(receipt, "first run")
    assert [link["relation"] for link in links_to(lead_lg, rec.claim_id)] == ["refutes"]
    if initial == "legacy":
        assert len(attempts_of(lead_lg, sha)) == 1
    else:
        stopped = row(lead_lg, "experiments", receipt)
        assert stopped["run_status"] == "error" and stopped["metrics"]["retry"] == checks.RETRY_UNAVAILABLE
        assert stopped["metrics"]["retry_of"] == str(rec.experiment_id)


def test_retry_compares_its_own_junit_counts(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "repo")
    sha = piece(repo, "p", {"tests/test_added.py": TEST_EXTRA})
    real, calls = rerun.run_checks, []

    def run(repo: Path, commit: str, specs: Any, *args: Any) -> Any:
        if commit != sha:
            return real(repo, commit, specs, *args)
        calls.append(1)
        unit = (rerun.CheckResult("unit", "fail", exit_code=1, tests=2) if len(calls) == 1
                else rerun.CheckResult("unit", "ok", tests=1))
        return [unit, rerun.CheckResult("value", "ok")], None

    monkeypatch.setattr(rerun, "run_checks", run)
    receipt = uuid.uuid4()
    run_result, record = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert run_result.retry_of is not None
    assert row(lead_lg, "experiments", run_result.retry_of)["metrics"]["tests_after"] == 2
    assert (run_result.integrity.tests_before, run_result.integrity.tests_after) == (2, 1)
    assert run_result.integrity.fewer_tests_in == ["unit"]
    assert record.outcome is not None and record.outcome.person
    replay, replayed = checks.verify(lead_lg, "p", sha, repo=repo, reported_by="impl", retry=True, receipt_id=receipt)
    assert replay.integrity.fewer_tests_in == ["unit"]
    assert replayed.outcome is not None and replayed.outcome.person
    assert len(calls) == 2


def test_check_verify_without_retry_runs_once(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    repo = flaky_repo(tmp_path / "repo", tmp_path / "ran-once")
    v, rec = checks.verify(lead_lg, "p", piece(repo, "p", {"impl.txt": "fixed\n"}), repo=repo, reported_by="impl")
    assert not v.all_passed and v.retry is None and rec.relation == "refutes" and rec.discarded_id is not None


# ------------------------------------------------------------------------------------- init's guard of a pytest suite

SPEC = "def test_spec():\n    assert open('impl.txt').read().strip() == 'fixed'\n"


def init_repo(root: Path, files: dict[str, str]) -> Path:
    """A repository with files, whose config.toml is what init proposes for them, the pytest command run by this
    python."""
    from benchbook.checks import proposals

    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git(root, "config", k, v)
    for path, text in {"impl.txt": "todo\n", **files}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    prop = proposals.propose(root)
    prop.checks["unit"] = re.sub(r"^python3? -m pytest", f"{shlex.quote(sys.executable)} -m pytest -p no:cacheprovider",
                                 prop.checks["unit"])
    (root / ".benchbook").mkdir()
    (root / ".benchbook" / "config.toml").write_text('project = "x"\n\n' + prop.toml())
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


@pytest.mark.parametrize(("files", "change"), [
    # the review of PR #67: a python_files pattern with a folder, and testpaths moved off the failing test
    ({"pytest.ini": "[pytest]\npython_files = qa/spec_*.py\n", "qa/spec_impl.py": SPEC},
     {"qa/spec_impl.py": "def test_spec():\n    assert True\n"}),
    ({"pytest.ini": "[pytest]\ntestpaths = qa\n", "qa/test_impl.py": SPEC,
      "other/test_ok.py": "def test_ok():\n    pass\n"}, {"pytest.ini": "[pytest]\ntestpaths = other\n"}),
    # the fourth review: a file a python_files pattern with a folder collects below it, and a BOM in pytest.ini
    ({"pytest.ini": "[pytest]\npython_files = qa/*spec.py\n", "qa/nested/example_spec.py": SPEC},
     {"qa/nested/example_spec.py": "def test_spec():\n    assert True\n"}),
    ({"pytest.ini": "\ufeff[pytest]\ntestpaths = qa\n", "qa/test_impl.py": SPEC,
      "other/test_ok.py": "def test_ok():\n    pass\n"}, {"pytest.ini": "\ufeff[pytest]\ntestpaths = other\n"}),
    # a helper beside the tests of a wildcard testpaths
    ({"pytest.ini": "[pytest]\ntestpaths = packages/*/checks\n",
      "packages/a/checks/helpers.py": "def expected():\n    return 'fixed'\n",
      "packages/a/checks/test_impl.py": "from helpers import expected\n\n\ndef test_spec():\n"
                                        "    assert open('impl.txt').read().strip() == expected()\n"},
     {"packages/a/checks/helpers.py": "def expected():\n    return open('impl.txt').read().strip()\n"}),
])
def test_a_weakened_suite_under_inits_guard_is_not_verified(tmp_path: Path, vtmp: Path, lead_lg: Ledger,
                                                             files: dict[str, str], change: dict[str, str]) -> None:
    repo = init_repo(tmp_path / "repo", files)
    sha = piece(repo, "weak", change)
    v, rec = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.integrity.guard_weakened_files == [*change]
    assert rec.outcome is not None and rec.outcome.decision is None and rec.outcome.person


PYPROJECT = "[project]\nname = 'x'\ndependencies = ['a==1']\n\n[tool.pytest.ini_options]\ntestpaths = ['tests']\n"


@pytest.mark.parametrize(("base", "change", "weakened"), [
    # parsed: a dependency or a comment is no change to what pytest reads
    ({"pyproject.toml": PYPROJECT}, {"pyproject.toml": PYPROJECT.replace("a==1", "a==2")}, []),
    ({"tox.ini": "[pytest]\ntestpaths = tests\n"}, {"tox.ini": "# the suite\n[pytest]\ntestpaths = tests\n"}, []),
    ({"pkg/pyproject.toml": PYPROJECT}, {"pkg/pyproject.toml": PYPROJECT.replace("a==1", "a==2")}, []),
    # another tool's file: its own tables, or a file that is no ini file and does not mention pytest
    ({"ruff.toml": "line-length = 100\n"}, {"ruff.toml": "line-length = 120\n"}, []),
    ({"deploy/site.cfg": "server {\n}\n"}, {"deploy/site.cfg": "server {\n  listen 80;\n}\n"}, []),
    # an option added at the end is a weakening, and so is a config pytest reads before the old one, or a first one
    ({"pyproject.toml": PYPROJECT}, {"pyproject.toml": PYPROJECT + "addopts = '-p no:warnings'\n"}, ["pyproject.toml"]),
    ({"pyproject.toml": PYPROJECT}, {"pytest.ini": "[pytest]\n"}, ["pytest.ini"]),
    ({}, {"pytest.ini": "[pytest]\naddopts = -k 'not fixed'\n"}, ["pytest.ini"]),
    ({"setup.cfg": "[metadata]\nname = x\n"}, {"setup.cfg": "[metadata]\nname = x\n\n[tool:pytest]\naddopts = -x\n"},
     ["setup.cfg"]),
    # the fourth review of PR #67: the config pytest reads was changed where the root's parsed config did not see it,
    # a pytest.ini with a UTF-8 BOM (unreadable to the parser at both commits, so "equal")
    ({"pytest.ini": "\ufeff[pytest]\ntestpaths = tests\n"}, {"pytest.ini": "\ufeff[pytest]\ntestpaths = other\n"},
     ["pytest.ini"]),
    # cd pkg && pytest
    ({"pkg/pytest.ini": "[pytest]\ntestpaths = tests\n"}, {"pkg/pytest.ini": "[pytest]\ntestpaths = other\n"},
     ["pkg/pytest.ini"]),
    ({"pkg/pyproject.toml": PYPROJECT}, {"pkg/pyproject.toml": PYPROJECT + "addopts = '-k not_fixed'\n"},
     ["pkg/pyproject.toml"]),
    # pytest -c configs/custom.ini, and a TOML one
    ({"configs/custom.ini": "[pytest]\ntestpaths = tests\n"}, {"configs/custom.ini": "[pytest]\ntestpaths = other\n"},
     ["configs/custom.ini"]),
    ({"ci/pt.toml": "[pytest]\naddopts = ['-x']\n"}, {"ci/pt.toml": "[pytest]\naddopts = ['-k', 'not fixed']\n"},
     ["ci/pt.toml"]),
    # pytest 8 reads pytest.ini, not the pytest.toml pytest 9 picks first
    ({"pytest.toml": "[pytest]\n", "pytest.ini": "[pytest]\ntestpaths = tests\n"},
     {"pytest.ini": "[pytest]\ntestpaths = other\n"}, ["pytest.ini"]),
    # a dedicated file by its bytes, and a config that does not parse at either commit
    ({"pytest.ini": "[pytest]\ntestpaths = tests\n"}, {"pytest.ini": "# the suite\n[pytest]\ntestpaths = tests\n"},
     ["pytest.ini"]),
    ({"tox.ini": "[pytest\naddopts = -x\n"}, {"tox.ini": "[pytest\naddopts = -k not_fixed\n"}, ["tox.ini"]),
    ({"ci/x.cfg": "addopts -x\n[pytest]\n"}, {"ci/x.cfg": "addopts -k\n[pytest]\n"}, ["ci/x.cfg"]),
])
def test_a_change_to_the_pytest_config_is_a_weakening_whatever_the_guard(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, base: dict[str, str], change: dict[str, str],
        weakened: list[str]) -> None:
    """The review of PR #67: a commit moved pytest.ini's testpaths off the failing test, and the guard init wrote did
    not name pytest.ini. Every file pytest may read as its config is compared, in any folder, for every guard."""
    repo = make_repo(tmp_path / "repo")
    for name, text in base.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "config")
    sha = piece(repo, "p", {"impl.txt": "fixed\n", **change})
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.integrity.guard_weakened_files == weakened and v.integrity.guard_files == weakened


@pytest.mark.parametrize(("args", "name"), [
    ("@ci/args.txt", "ci/args.txt"), ("-c ci/pytest.conf", "ci/pytest.conf"),
    # /code-review: a shell operator or redirection right after the file name
    ("@ci/args.txt; status=$?; exit $status", "ci/args.txt"), ("--config-file=ci/pytest.conf&&true", "ci/pytest.conf"),
    ("-c ci/pytest.conf>log.txt", "ci/pytest.conf"),
])
def test_a_file_a_check_hands_pytest_is_guarded(tmp_path: Path, vtmp: Path, lead_lg: Ledger, args: str,
                                                name: str) -> None:
    """The fourth review of PR #67: a check reads pytest's options from a file of any name (pytest -c, @ in pytest
    8.2), which the guard did not name."""
    repo = make_repo(tmp_path / "repo", CONFIG.replace('--junitxml={junit}"', f'--junitxml={{junit}} {args}"'))
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text("-q\n" if name.endswith(".txt") else "[pytest]\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "args")
    sha = piece(repo, "p", {"impl.txt": "fixed\n", name: "-k not_fixed\n" if name.endswith(".txt") else "[x]\n"})
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.integrity.guard_weakened_files == [name]


@pytest.mark.parametrize(("args", "files", "change"), [
    # the review of PR #67 (growth-launch): pytest @args.txt, and args.txt reads @selector.txt
    ("@args.txt", {"args.txt": "-q\n@selector.txt\n", "selector.txt": "tests/test_impl.py\n"},
     {"selector.txt": "tests/test_extra.py\n"}),
    # a '#' inside a word is part of the name for the shell and pytest
    ("@selection#1.txt", {"selection#1.txt": "tests/test_impl.py\n"}, {"selection#1.txt": "tests/test_extra.py\n"}),
    # an arguments file the addopts of pytest's config names
    ("", {"pytest.ini": "[pytest]\naddopts = @ci/sel.txt\n", "ci/sel.txt": "tests/test_impl.py\n"},
     {"ci/sel.txt": "tests/test_extra.py\n"}),
])
def test_a_file_pytest_reads_its_arguments_from_is_guarded(tmp_path: Path, vtmp: Path, lead_lg: Ledger, args: str,
                                                           files: dict[str, str], change: dict[str, str]) -> None:
    """The review of PR #67: a failing test swapped for a passing one in an arguments file that another arguments
    file (or a config's addopts) names, or whose name has a '#', was no guarded change; pytest passed."""
    repo = make_repo(tmp_path / "repo", CONFIG.replace(" tests --junitxml=", f" {args} --junitxml="))
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "args")
    sha = piece(repo, "p", change)
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed  # the failing test is no longer run
    assert v.integrity.guard_weakened_files == [*change]


@pytest.mark.parametrize(("budget", "weakened"), [
    # review of the fix: configs with an e-mail address in them spent the reads before the files args.txt leads to
    (6, ["selector.txt"]),
    # a file left unread is unknown, never no change: every changed file goes to a person
    (2, ["notes.txt", "selector.txt"]),
])
def test_the_files_a_check_names_are_read_first_and_the_rest_counts_as_unknown(
        tmp_path: Path, vtmp: Path, lead_lg: Ledger, monkeypatch: pytest.MonkeyPatch, budget: int,
        weakened: list[str]) -> None:
    from benchbook.checks import guard

    monkeypatch.setattr(guard, "MAX_ARGUMENT_READS", budget)
    repo = make_repo(tmp_path / "repo", CONFIG.replace(" tests --junitxml=", " @args.txt --junitxml="))
    files = {"args.txt": "@mid.txt\n", "mid.txt": "@selector.txt\n", "selector.txt": "tests/test_impl.py\n",
             "notes.txt": "a\n"}
    for i in range(3):
        files[f"pkg{i}/pyproject.toml"] = "[project]\nname = 'x'\nauthors = [{email = 'dev@example.com'}]\n"
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "args")
    sha = piece(repo, "p", {"selector.txt": "tests/test_extra.py\n", "notes.txt": "b\n"})
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert sorted(v.integrity.guard_weakened_files) == weakened


@pytest.mark.parametrize(("cmd", "named"), [
    # the review of PR #67: the shell and pytest read the whole word, shlex stopped at the '#'
    ("pytest @selection#1.txt", ["selection#1.txt"]),
    ("pytest -q  # -c ci/pt.ini", []),
    ("pytest -k 'a #b' @ci/args.txt;# @old.txt", ["ci/args.txt"]),
    ('pytest "#x" -c ci/pt.ini', ["ci/pt.ini"]),
])
def test_a_hash_starts_a_comment_only_at_the_start_of_a_word(cmd: str, named: list[str]) -> None:
    from benchbook.checks import pytestcfg

    assert pytestcfg.files_named(cmd) == named


@pytest.mark.parametrize(("cmd", "named"), [
    # the review of PR #67: nginx's -c is no pytest option
    ("nginx -t -c conf/nginx.conf", []),
    ("sh -c 'nginx -t -c conf/nginx.conf'", []),
    ("pytest -q\nnginx -t -c conf/nginx.conf", []),
    ("nginx -t -c conf/nginx.conf && pytest -c ci/pt.ini", ["ci/pt.ini"]),
    ("nginx -t -c conf/nginx.conf\npytest -q @ci/args.txt", ["ci/args.txt"]),
    # pytest by any path or runner, in a quoted script, or through PYTEST_ADDOPTS whatever runs it
    ("uv run pytest --config-file=ci/pt.ini", ["ci/pt.ini"]),
    ("python3 -m pytest -cci/pt.ini", ["ci/pt.ini"]),
    (".venv/bin/py.test @ci/args.txt", ["ci/args.txt"]),
    ("timeout 600 coverage run -m pytest @ci/args.txt >log 2>&1", ["ci/args.txt"]),
    ("sh -c 'cd pkg && pytest -c ci/pt.ini'", ["ci/pt.ini"]),
    ("PYTEST_ADDOPTS='-c ci/pt.ini' make test", ["ci/pt.ini"]),
    ("pytest -q \\\n  @ci/args.txt", ["ci/args.txt"]),
    # review of the fix: a runner that forwards its arguments to pytest without naming it, a make variable included
    ("tox -e py -- @ci/sel.txt", ["ci/sel.txt"]),
    ("nox -s tests -- -c ci/pt.ini", ["ci/pt.ini"]),
    ("hatch run test @ci/args.txt", ["ci/args.txt"]),
    ("make test PYTEST_ARGS='@ci/args.txt'", ["ci/args.txt"]),
    ("make test ARGS='-q -c ci/pt.ini'", ["ci/pt.ini"]),
    ("just test @ci/args.txt", ["ci/args.txt"]),
    ("poetry run tests -c ci/pt.ini", ["ci/pt.ini"]),
    ("pdm run test @ci/args.txt", ["ci/args.txt"]),
    # argparse takes one '=' off -c=...
    ("pytest -c=ci/custom.cfg", ["ci/custom.cfg"]),
    ("pytest -c==ci/odd.cfg", ["=ci/odd.cfg"]),
])
def test_a_file_counts_only_when_pytest_is_handed_it(cmd: str, named: list[str]) -> None:
    from benchbook.checks import pytestcfg

    assert pytestcfg.files_named(cmd) == named


def test_another_programs_config_is_no_pytest_config(tmp_path: Path, vtmp: Path, lead_lg: Ledger) -> None:
    """The review of PR #67: a check's `nginx -t -c conf/nginx.conf` made any change to that file a weakening."""
    repo = make_repo(tmp_path / "repo", CONFIG.replace('cmd = "grep -qx ok value.txt"',
                                                       'cmd = "grep -qx ok value.txt || nginx -t -c conf/nginx.conf"'))
    (repo / "conf").mkdir()
    (repo / "conf" / "nginx.conf").write_text("server {\n}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "nginx")
    sha = piece(repo, "p", {"impl.txt": "fixed\n", "conf/nginx.conf": "server {\n  listen 80;\n}\n"})
    v, _ = checks.verify(lead_lg, "media", sha, repo=repo, reported_by="impl")
    assert v.all_passed and v.integrity.guard_weakened_files == []
