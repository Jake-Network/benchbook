"""Out-of-scope findings captured from an implementer's final report (spec §8 P1, docs/code-findings.md): the parser on
real-shaped SubagentStop and SubagentHandback inputs, the claims the hook writes, dedup across reports, the token
path, and the accept/reject commands with the open-findings query of docs/code-findings.md."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from benchbook import Ledger, config
from benchbook.code import findings
from benchbook.code.findings import FINDING_DOMAIN, finding_hash, parse
from benchbook.config import write_config
from benchbook.core.brief import compile_brief
from benchbook.errors import BenchbookError
from benchbook.hooks import spooler
from benchbook.hooks import subagent as hooks
from benchbook.hooks.citations import extract_text
from benchbook.hooks.subagent import process

from .conftest import make_project
from .writer import as_writer, issue

FX = Path(__file__).parent / "fixtures" / "hooks" / "findings"
DOC = Path(__file__).resolve().parent.parent / "docs" / "code-findings.md"
THUMB = "src/app/modules/media/thumbnail.py"
# the repository files the fixture reports name (a report counts only when it names a file of the repository)
REPORTED = (THUMB, "src/app/modules/media/cdn.py", "src/app/modules/publish/client.py",
            "src/app/modules/export/csv.py", "docs/decisions.md", "src/app.py", "README.md")


def _event(name: str, cwd: Path) -> dict[str, Any]:
    return json.loads((FX / name).read_text(encoding="utf-8").replace("{CWD}", str(cwd)))  # type: ignore[no-any-return]


def _repo(path: Path, project: str, heading: str | None, *, git: bool = True) -> Path:
    """A project folder. git: also a .git directory (enough for checks.run.find_repo) and the files the fixture
    reports name, so their findings count as this repository's (findings.names_repo_file)."""
    write_config(path, project)
    if git:
        if not (path / ".git").exists():
            (path / ".git").mkdir()
        for rel in REPORTED:
            if not (path / rel).exists():
                (path / rel).parent.mkdir(parents=True, exist_ok=True)
                (path / rel).write_text("x\n", encoding="utf-8")
    if heading is not None:
        with (path / ".benchbook" / "config.toml").open("a", encoding="utf-8") as f:
            f.write(f'\n[report]\nout_of_scope_heading = "{heading}"\n')
    return path


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _git_repo(path: Path, project: str, heading: str | None = "범위 밖") -> Path:
    """A git repository with one commit, the benchbook config and the files the fixture reports name."""
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _git(path, "config", k, v)
    _repo(path, project, heading)
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "base")
    return path


def _findings(lg: Ledger) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT c.*, s.status, s.n_support FROM benchbook.claims c"
                           " JOIN benchbook.v_claim_status s ON s.id = c.id"
                           " WHERE c.project_id = %s AND 'out-of-scope' = ANY(c.tags) ORDER BY c.created_at",
                           (lg.project_id,))


def _notes(lg: Ledger) -> list[dict[str, Any]]:
    return lg.sql_internal("SELECT * FROM benchbook.claims WHERE project_id = %s AND 'auto-captured' = ANY(tags)",
                           (lg.project_id,))


def _by_file(rows: list[dict[str, Any]], path: str) -> dict[str, Any]:
    [row] = [r for r in rows if r["payload"].get("file") == path]
    return row


@pytest.fixture
def code_project(db_url: str) -> str:
    return make_project(db_url, metric="checks_passed", direction="max", pack="code",
                        settings={"partition_key": "piece"})


@pytest.fixture
def lead(db_url: str, code_project: str) -> Ledger:
    return Ledger.open(project=code_project, agent="lead", database_url=db_url)


@pytest.fixture
def ko_repo(tmp_path: Path, code_project: str) -> Path:
    return _repo(tmp_path, code_project, "범위 밖")


# ---------------------------------------------------------------------- the parser


def test_korean_report_with_nested_items_and_a_file(tmp_path: Path) -> None:
    found = parse(extract_text(_event("subagent_stop_ko.json", tmp_path)), "범위 밖")
    assert [f.text for f in found] == [
        f"`{THUMB}:88`의 리사이즈가 EXIF 회전을 무시합니다.",
        "인증 토큰 갱신이 로그아웃과 경쟁합니다. 재현은 못 했고 로그에서 두 번 봤습니다.",  # a wrapped line
        "mod:billing 청구서 합계가 할인 적용 전 금액으로 반올림됩니다",
    ]
    # nested items are details of their parent, not findings; the item's own path wins over the details' one
    assert found[0].details.splitlines() == ["- 세로 사진이 눕혀진 채 저장됩니다.",
                                             "- tests/media/test_thumbnail.py에는 이 경우가 없습니다."]
    assert found[0].paths == (THUMB,) and found[0].file == THUMB
    assert found[1].paths == () and found[1].details == ""
    assert found[2].modules == ("mod:billing",) and found[0].modules == ()
    # "## 변경 내용" and "## 다음 단계" are other sections
    assert not any("리뷰" in f.text or "해시 비교" in f.text for f in found)


def test_english_bold_heading_numbered_items(tmp_path: Path) -> None:
    found = parse(extract_text(_event("subagent_stop_en.json", tmp_path)), "Out of scope")
    assert [f.file for f in found] == [THUMB, "scripts/seed.sh", None]
    assert "ERROR: relation" in found[1].details and found[1].text.endswith("fails on a clean database:")
    # prose is not a path: "Read/write", "os.path", "hooks.process"
    assert found[2].paths == ()
    assert not any("Nothing else" in f.text for f in found)  # the next bold line ends the section


def test_no_section_and_empty_sections(tmp_path: Path) -> None:
    assert parse(extract_text(_event("subagent_stop_no_section.json", tmp_path)), "범위 밖") == []
    # a heading followed by the next heading, and a bold section that only says "없음"
    assert parse(extract_text(_event("subagent_stop_empty_section.json", tmp_path)), "범위 밖") == []
    assert parse("## 범위 밖\n- \n- N/A\n- None.\n", "범위 밖") == []


def test_section_rules() -> None:
    assert [f.text for f in parse("### 범위 밖:\n- a\n", "범위 밖")] == ["a"]
    assert parse("## 범위 밖 발견\n- a\n", "범위 밖") == []  # the heading must be the configured one
    assert parse("## Out of scope\n- a\n", "범위 밖") == []
    text = "## Out of scope\n- a\n### media\n- b\n---\n- c\n"  # a deeper heading groups; a break ends
    assert [f.text for f in parse(text, "out of scope")] == ["a", "b"]
    text = "## Out of scope\n```\n## Next\n- in a fence\n```\n- d\n\nA closing paragraph.\n- e\n"
    assert [f.text for f in parse(text, "Out of scope")] == ["d", "e"]
    assert [f.text for f in parse("**Out of scope**:\n- f\n## Next\n- g\n", "Out of Scope")] == ["f"]
    assert [f.text for f in parse("## Out of scope\n- [ ] h\n- h\n", "Out of scope")] == ["h"]  # one per key


def test_paths(tmp_path: Path) -> None:
    root = str(tmp_path)
    [f] = parse(f"## X\n- {root}/src/a.py:12 and ./lib/b.ts#L3 and /etc/passwd and ../up.py\n", "X", (root,))
    assert f.paths == ("src/a.py", "lib/b.ts")
    assert f.written == (("src/a.py", f"{root}/src/a.py"), ("lib/b.ts", ""))
    # the longest root wins: a worktree inside the main checkout is its own root
    wt = f"{root}/.claude/worktrees/w5"
    [f] = parse(f"## X\n- {wt}/docs/decisions.md:52 and {root}/../elsewhere/x.py\n", "X", (root, wt))
    assert f.paths == ("docs/decisions.md",) and f.written == (("docs/decisions.md", f"{wt}/docs/decisions.md"),)
    [f] = parse(f"## X\n- {root}/src/a.py and src/b.py\n", "X")  # no root: relative paths only
    assert f.paths == ("src/b.py",) and f.written == (("", f"{root}/src/a.py"), ("src/b.py", ""))
    [f] = parse("## X\n- see hooks.py, config.toml, `src/media` and src/app/modules/media/\n", "X")
    assert f.paths == ("src/media", "hooks.py", "config.toml", "src/app/modules/media/")
    [f] = parse("## X\n- 설정은 config.py에서 읽고 https://example.com/a/b.py 는 링크입니다\n", "X")
    assert f.paths == ("config.py",)


def test_dedup_key() -> None:
    a = finding_hash(THUMB, f"`{THUMB}:88`의 리사이즈가 EXIF 회전을 무시합니다.")
    assert a == finding_hash(THUMB, f"{THUMB}:88의  리사이즈가 exif 회전을 무시합니다")
    assert a != finding_hash(None, f"{THUMB}:88의 리사이즈가 EXIF 회전을 무시합니다")
    assert a != finding_hash(THUMB, f"{THUMB}:89의 리사이즈가 EXIF 회전을 무시합니다")
    # the stored domains never change: the auto-capture one keeps its pre-rename name, the finding one is pinned
    assert FINDING_DOMAIN == b"benchbook:out-of-scope\0" and hooks.CAPTURE_DOMAIN == b"assay:auto-captured\0"
    assert finding_hash("a.py", "**X** y.") == hashlib.sha256(FINDING_DOMAIN + b"a.py\0x y").hexdigest()


# ---------------------------------------------------------------------- config


def test_report_config(tmp_path: Path) -> None:
    assert config.load(_repo(tmp_path / "a", "p", "범위 밖")).out_of_scope_heading == "범위 밖"
    assert config.load(_repo(tmp_path / "b", "p", None)).out_of_scope_heading is None
    assert config.parse_report(None) is None and config.parse_report({}) is None
    for table, words in (({"out_of_scope": "x"}, "unknown key out_of_scope"), ({"out_of_scope_heading": 1}, "one line"),
                         ({"out_of_scope_heading": " "}, "one line"), ({"out_of_scope_heading": "a\nb"}, "one line"),
                         ("x", "must be a table")):
        with pytest.raises(BenchbookError, match=words):
            config.parse_report(table)


def test_report_config_imports_nothing_heavy(tmp_path: Path) -> None:
    """The hook entry loads config.toml at every worker stop: [report] must not pull the database layer in."""
    _repo(tmp_path, "p", "범위 밖")
    code = ("import sys; from pathlib import Path; from benchbook import config; c = config.load(Path(sys.argv[1]));"
            "assert c.out_of_scope_heading == '범위 밖';"
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('psycopg', 'typer', 'jsonschema', 'pydantic')"
            " or m.startswith(('benchbook.core.ledger', 'benchbook.db', 'benchbook.code.findings'))))")
    p = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, check=True)
    assert p.stdout.strip() == "[]"


# ---------------------------------------------------------------------- what the hook records


def test_each_item_becomes_one_claim(ko_repo: Path, lead: Ledger) -> None:
    data = _event("subagent_stop_ko.json", ko_repo)
    text = extract_text(data)
    assert process("subagent-stop", data, accepted=True).startswith("captured:c:")  # the note, as before
    rows = _findings(lead)
    assert len(rows) == len(parse(text, "범위 밖")) == 3
    assert len(_notes(lead)) == 1
    for r in rows:
        assert (r["kind"], r["author"], r["status"], r["n_support"]) == ("observation", "hook", "proposed", 1)
        assert r["payload"]["source"] == {"session_id": "9b1f3c2e-sess", "event": "SubagentStop",
                                          "agent_id": "a71c0d", "agent_type": "implementer"}
        assert r["payload"]["heading"] == "범위 밖"
    thumb = _by_file(rows, THUMB)
    assert thumb["tags"] == ["out-of-scope", f"file:{THUMB}"]
    assert thumb["statement"] == f"`{THUMB}:88`의 리사이즈가 EXIF 회전을 무시합니다."
    assert thumb["payload"]["details"].startswith("- 세로 사진이")
    assert [r["tags"] for r in rows if "billing" in r["statement"]] == [["out-of-scope", "mod:billing"]]
    # the report is one source, supporting every finding it names
    [src] = lead.sql_internal("SELECT * FROM benchbook.sources WHERE project_id = %s", (lead.project_id,))
    digest = hashlib.sha256(text.encode()).hexdigest()
    assert (src["uri"], src["sha256"]) == (f"subagent-report:sha256:{digest}", digest)
    assert "implementer" in src["title"] and "a71c0d" in src["title"]
    links = lead.sql_internal("SELECT dst_id FROM benchbook.links WHERE project_id = %s AND src_id = %s"
                              " AND relation = 'supports'", (lead.project_id, src["id"]))
    assert {x["dst_id"] for x in links} == {r["id"] for r in rows}


def test_a_repeated_item_adds_evidence_not_a_claim(ko_repo: Path, lead: Ledger) -> None:
    first, second = _event("subagent_stop_ko.json", ko_repo), _event("subagent_stop_repeat.json", ko_repo)
    process("subagent-stop", first, accepted=True)
    process("subagent-stop", second, accepted=True)
    distinct = {f.key for d in (first, second) for f in parse(extract_text(d), "범위 밖")}
    rows = _findings(lead)
    assert len(rows) == len(distinct) == 4  # 3 + the cdn finding; the thumbnail one twice, once within a report
    thumb = _by_file(rows, THUMB)
    assert thumb["n_support"] == 2 and thumb["payload"]["source"]["agent_id"] == "a71c0d"  # first reporter kept
    assert _by_file(rows, "src/app/modules/media/cdn.py")["n_support"] == 1
    # a retried report (a replay after a transient failure) writes nothing new
    process("subagent-stop", second, accepted=True)
    assert [(r["id"], r["n_support"]) for r in _findings(lead)] == [(r["id"], r["n_support"]) for r in rows]
    assert len(lead.sql_internal("SELECT id FROM benchbook.sources WHERE project_id = %s", (lead.project_id,))) == 2


def test_no_section_or_an_empty_one_records_no_finding(ko_repo: Path, lead: Ledger) -> None:
    for name in ("subagent_stop_no_section.json", "subagent_stop_empty_section.json"):
        assert process("subagent-stop", _event(name, ko_repo), accepted=True).startswith("captured:c:")
    assert _findings(lead) == [] and len(_notes(lead)) == 2
    assert lead.sql_internal("SELECT id FROM benchbook.sources WHERE project_id = %s", (lead.project_id,)) == []


def test_other_packs_and_an_unset_heading_change_nothing(tmp_path: Path, db_url: str, code_project: str,
                                                         lead: Ledger) -> None:
    core = make_project(db_url)
    core_lg = Ledger.open(project=core, agent="lead", database_url=db_url)
    for repo, lg in ((_repo(tmp_path / "core", core, "범위 밖"), core_lg),
                     (_repo(tmp_path / "unset", code_project, None), lead)):
        assert process("subagent-stop", _event("subagent_stop_ko.json", repo), accepted=True).startswith("captured:")
        assert _findings(lg) == [] and len(_notes(lg)) == 1


def test_piece_comes_from_the_runs_own_attempts(ko_repo: Path, lead: Ledger, code_project: str,
                                               db_url: str) -> None:
    """A report that cites the attempt it recorded is not captured as a note, but its findings are, tagged with the
    piece of that attempt."""
    impl = Ledger.open(project=code_project, agent="impl-1", database_url=db_url)
    e = impl.record_experiment({"piece": "media-upload-dedupe", "checks": ["unit"]},
                               {"checks_passed": 1, "checks_total": 1}, code_ref="3f9a2c1")
    ref = f"e:{str(e.id)[:8]}"
    start = datetime.now(UTC) - timedelta(minutes=1)
    rows = [{"timestamp": start.isoformat(), "message": {"content": [
                {"type": "tool_use", "id": "b1", "name": "Bash",
                 "input": {"command": "benchbook --agent impl-1 exp run --config '{}' -- uv run pytest"}}]}},
            {"timestamp": (start + timedelta(seconds=5)).isoformat(), "message": {"content": [
                {"type": "tool_result", "tool_use_id": "b1", "content": f"benchbook: recorded {ref} improved"}]}}]
    transcript = ko_repo / "agent-a71c0d.jsonl"
    transcript.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    data = _event("subagent_stop_ko.json", ko_repo)
    data["agent_transcript_path"] = str(transcript)
    data["last_assistant_message"] = f"Recorded {ref}.\n\n" + data["last_assistant_message"]
    assert process("subagent-stop", data, accepted=True) == "cited"
    found = _findings(lead)
    assert len(found) == 3 and _notes(lead) == []
    assert all("piece:media-upload-dedupe" in r["tags"] and r["payload"]["piece"] == "media-upload-dedupe"
               for r in found)


def test_piece_comes_from_the_reports_commit(tmp_path: Path, lead: Ledger, code_project: str) -> None:
    """PR #4 issue 3: an implementer that records no attempt and reports `커밋: <sha>` gets its findings tagged with
    the piece the automatic re-run takes from that commit (verify_requests.reported_target), so the piece's
    `--here` brief shows them."""
    from benchbook.core.brief import compile_brief
    from benchbook.packs.code.brief import changed_scope

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-q", "-b", "main")
    for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", k, v)
    _repo(repo, code_project, "범위 밖")
    with (repo / ".benchbook" / "config.toml").open("a", encoding="utf-8") as f:
        f.write('\n[guard]\nbase = "main"\n')
    git("add", "-A")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "hook-piece")
    (repo / "src" / "app" / "utils").mkdir(parents=True)
    (repo / "src" / "app" / "utils" / "sku.py").write_text("def split(s):\n    return s.split('-')\n")
    git("add", "-A")
    git("commit", "-qm", "sku")
    sha = git("rev-parse", "HEAD")
    data = _event("subagent_stop_one_line.json", repo)
    data["last_assistant_message"] = data["last_assistant_message"] + f"커밋: {sha}\n"
    assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    [row] = _findings(lead)
    assert "piece:hook-piece" in row["tags"] and row["payload"]["piece"] == "hook-piece"
    brief = compile_brief(lead, None, 2000, log=False, tags=changed_scope(repo), repo=repo)
    assert "Scope: piece:hook-piece" in brief
    findings = brief.split("## Open out-of-scope findings", 1)[1].split("\n## ", 1)[0]
    assert findings.startswith(" (1 of 1)") and "publish/client.py" in findings


def test_the_handback_carries_the_findings_once(tmp_path: Path, code_project: str, lead: Ledger,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path, code_project, "Out of scope")
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "state"))
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    back = _event("handback.json", repo)
    stop = {**_event("subagent_stop_en.json", repo), "session_id": back["session_id"], "agent_id": back["agent_id"]}
    for data in (stop, back):  # the closing SubagentStop is queued first and must not add its own section
        spooler._write_spool(spool, {"event": "subagent-stop", "project": code_project, "data": data,
                                   "accepted": True, "out_of_scope_heading": "Out of scope"})
        time.sleep(0.05)
    s = spooler.replay_now(spool)
    assert (s.captured, s.skipped, s.ok) == (1, 1, True)
    [row] = _findings(lead)
    assert row["tags"] == ["out-of-scope", "file:src/app/modules/export/csv.py"]
    assert row["payload"]["source"]["tool_name"] == "SubagentHandback"


def test_the_heading_is_kept_with_the_queued_report(ko_repo: Path, code_project: str, lead: Ledger,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(ko_repo / "state"))
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "implementer")
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(_event("subagent_stop_ko.json", ko_repo))))
    hooks.main("subagent-stop")
    spool = spooler._spool_dir()
    [entry] = spool.glob("*.json")
    assert json.loads(entry.read_text(encoding="utf-8"))["out_of_scope_heading"] == "범위 밖"
    _repo(ko_repo, code_project, None)  # the heading is removed before the replay: the run's setting still holds
    assert spooler.replay_now(spool).captured == 1
    assert len(_findings(lead)) == 3
    # a report queued without the heading (an earlier build, or the heading unset) records no finding
    spooler._write_spool(spool, {"event": "subagent-stop", "project": code_project, "accepted": True,
                               "data": _event("subagent_stop_repeat.json", ko_repo)})
    assert spooler.replay_now(spool).captured == 1 and len(_findings(lead)) == 3
    assert "out-of-scope findings: 3 (3 new)" in (spooler._state_dir() / "hook.log").read_text(encoding="utf-8")


def test_under_a_token_the_hook_writes_as_its_agent(ko_repo: Path, code_project: str, lead: Ledger, db_url: str,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Dedup does not depend on the author: a finding first recorded in local mode (author hook) gets the report
    written under a token as evidence, and a new finding is authored by the token's agent while its payload still
    names the subagent."""
    process("subagent-stop", _event("subagent_stop_ko.json", ko_repo), accepted=True)
    monkeypatch.delenv("BENCHBOOK_AGENT", raising=False)
    monkeypatch.setenv("BENCHBOOK_DATABASE_URL", as_writer(db_url))
    monkeypatch.setenv("BENCHBOOK_TOKEN", issue(db_url, code_project, "lead-2", "orchestrator"))
    assert process("subagent-stop", _event("subagent_stop_repeat.json", ko_repo), accepted=True).startswith("captured")
    rows = _findings(lead)
    assert len(rows) == 4
    thumb, cdn = _by_file(rows, THUMB), _by_file(rows, "src/app/modules/media/cdn.py")
    assert (thumb["author"], thumb["n_support"]) == ("hook", 2)
    assert cdn["author"] == "lead-2" and cdn["payload"]["source"]["agent_id"] == "c9d8e7"
    authors = lead.sql_internal("SELECT author FROM benchbook.sources WHERE project_id = %s ORDER BY created_at",
                                (lead.project_id,))
    assert [a["author"] for a in authors] == ["hook", "lead-2"]


# ------------------------------------------------------------------ deciding, and the query of docs/code-findings.md


def _doc_queries() -> list[str]:
    section = DOC.read_text(encoding="utf-8").split("### Reading open findings", 1)[1]
    return re.findall(r"```sql\n(.*?)```", section, re.S)


def test_decisions_from_the_cli_and_the_open_findings_query(ko_repo: Path, lead: Ledger, db_url: str) -> None:
    process("subagent-stop", _event("subagent_stop_ko.json", ko_repo), accepted=True)
    process("subagent-stop", _event("subagent_stop_repeat.json", ko_repo), accepted=True)
    rows = _findings(lead)
    thumb, cdn = _by_file(rows, THUMB), _by_file(rows, "src/app/modules/media/cdn.py")
    tid, cid = f"c:{str(thumb['id'])[:8]}", f"c:{str(cdn['id'])[:8]}"
    module, counts = _doc_queries()

    def open_in_media() -> set[str]:
        return {f"c:{r['id'][:8]}" for r in lead.sql(module)["rows"]}

    assert open_in_media() == {tid, cid}
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url}
    env.pop("BENCHBOOK_PROJECT", None)

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True,
                              cwd=ko_repo, env=env, timeout=60)

    url = "https://github.com/org/repo/issues/12"
    r = cli("--json", "finding", "accept", tid, "--issue", url, "--oracle", "human", "--as", "human")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["status"] == "supported" and out["claim"] == tid
    shown = lead.get(tid)
    assert shown["status"]["status"] == "supported"
    assert {(x["relation"], x["src"]) for x in shown["links_in"]} >= {("cites", out["source"])}
    [d] = shown["decisions"]
    assert (d["oracle"], d["by"], d["rationale"]) == ("human", "human", f"accepted, follow-up {url}")
    [src] = lead.sql_internal("SELECT uri, title FROM benchbook.sources WHERE id::text LIKE %s",
                              (out["source"][2:] + "%",))
    assert src == {"uri": url, "title": "follow-up issue"}
    assert open_in_media() == {cid}  # decided: no longer listed for its module
    r = cli("decide", cid, "refuted", "--oracle", "human", "--rationale", "signed URLs are cached on purpose",
            "--as", "human")
    assert r.returncode == 0, r.stderr
    assert open_in_media() == set()
    assert lead.sql(counts)["rows"] == [{"open": 2, "accepted": 1, "rejected": 1}]


def test_add_explicit_files_are_preserved_in_a_file_scoped_brief(ko_repo: Path, lead: Ledger, db_url: str) -> None:
    files = ["Dockerfile", "app/users/[id]/page.tsx", "test data/case 1.txt"]
    sentence = "The build container includes debug tools"
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url}
    env.pop("BENCHBOOK_PROJECT", None)
    args = [arg for file in files for arg in ("--file", file)]
    result = subprocess.run([sys.executable, "-m", "benchbook.cli", "--agent", "lead", "finding", "add",
                             sentence, *args], capture_output=True, text=True, cwd=ko_repo, env=env, timeout=60)
    assert result.returncode == 0, result.stderr
    [finding] = _findings(lead)
    assert finding["statement"] == sentence and finding["payload"]["file"] == files[0]
    assert set(finding["tags"]) == {"out-of-scope", *(f"file:{file}" for file in files)}
    for file in files:
        assert sentence in compile_brief(lead, None, 2000, log=False, tags=[f"file:{file}"])


def test_add_explicit_file_already_in_prose_keeps_the_report_identity(lead: Ledger) -> None:
    path = "src/loader.py"
    sentence = f"`{path}` still caches errors"
    captured = findings.capture(lead, f"## Out of scope\n- {sentence}\n", "Out of scope", source={})
    noted = findings.record_noted(lead, sentence, [f"./{path}", "Dockerfile"])
    assert noted.claims == captured.claims
    assert captured.new == 1 and noted.new == 0
    [finding] = _findings(lead)
    assert finding["n_support"] == 2
    assert sentence in compile_brief(lead, None, 2000, log=False, tags=["file:Dockerfile"])
    assert sentence not in compile_brief(lead, None, 2000, log=False, tags=["file:Elsewhere"])


def test_accept_refuses_before_writing(ko_repo: Path, lead: Ledger, db_url: str) -> None:
    process("subagent-stop", _event("subagent_stop_ko.json", ko_repo), accepted=True)
    finding = f"c:{str(_by_file(_findings(lead), THUMB)['id'])[:8]}"
    other = lead.propose_claim("observation", "not a finding")
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url}
    env.pop("BENCHBOOK_PROJECT", None)

    def accept(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "benchbook.cli", "finding", "accept", *args],
                              capture_output=True, text=True, cwd=ko_repo, env=env, timeout=60)

    sources = "SELECT count(*) AS n FROM benchbook.sources WHERE project_id = %s"
    before = lead.sql_internal(sources, (lead.project_id,))
    url = "https://example.com/issues/1"
    for args, words in (([finding, "--issue", url, "--oracle", "human", "--agent", "impl-1"], "only orchestrator"),
                        ([f"c:{str(other.id)[:8]}", "--issue", url, "--oracle", "human", "--as", "human"],
                         "not an out-of-scope finding"),
                        ([finding, "--issue", "issue 12", "--oracle", "human", "--as", "human"], "--issue"),
                        ([finding, "--issue", url, "--oracle", "vibes", "--as", "human"], "--oracle"),
                        # review finding: decide refuses it on a claim only after the source was written
                        ([finding, "--issue", url, "--oracle", "environment", "--as", "human"], "environment")):
        r = accept(*args)
        assert r.returncode == 1 and words in r.stderr, (args, r.stderr)
    assert lead.sql_internal(sources, (lead.project_id,)) == before
    lead.decide(finding, "refuted", "human", "not a bug")
    r = accept(finding, "--issue", url, "--oracle", "human", "--as", "human")
    assert r.returncode == 1 and "already decided (refuted)" in r.stderr
    assert lead.sql_internal(sources, (lead.project_id,)) == before


# ---------------------------------------------------------------------- one-line reports and [report] agents (T05)

@pytest.mark.parametrize("line", [
    "범위 밖: `src/a.py`의 timeout 무시",
    "- 범위 밖: `src/a.py`의 timeout 무시",
    "**범위 밖:** `src/a.py`의 timeout 무시",
    "**범위 밖**: `src/a.py`의 timeout 무시",
    "범위 밖：`src/a.py`의 timeout 무시",
])
def test_a_one_line_finding(line: str) -> None:
    [f] = parse(f"done at a1b2c3d.\n{line}\n", "범위 밖")
    assert f.text == "`src/a.py`의 timeout 무시" and f.file == "src/a.py"


@pytest.mark.parametrize("line", ["범위 밖: 없음", "범위 밖:", "## 범위 밖: x", "범위: x"])
def test_one_line_forms_that_are_not_findings(line: str) -> None:
    assert parse(f"{line}\n", "범위 밖") == []


def test_report_agents_config(tmp_path: Path) -> None:
    assert config.parse_report_agents({"agents": ["*"]}) == ["*"]
    assert config.parse_report_agents({"out_of_scope_heading": "x"}) == [] == config.parse_report_agents(None)
    for bad in ("*", [""], [1]):
        with pytest.raises(BenchbookError, match="agents must be a list"):
            config.parse_report_agents({"agents": bad})
    assert config.parse_report({"out_of_scope_heading": "x", "agents": ["*"]}) == "x"


def test_report_agents_take_findings_without_a_note(ko_repo: Path, lead: Ledger) -> None:
    data = _event("subagent_stop_one_line.json", ko_repo)
    assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    [row] = _findings(lead)
    assert row["payload"]["file"] == "src/app/modules/publish/client.py" and _notes(lead) == []


def test_the_hook_spools_a_listed_agents_report_as_findings_only(ko_repo: Path, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    with (ko_repo / ".benchbook" / "config.toml").open("a", encoding="utf-8") as f:
        f.write('agents = ["*"]\n')
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    data = _event("subagent_stop_one_line.json", ko_repo)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    hooks._main("subagent-stop", None)
    [entry] = [json.loads(p.read_text()) for p in (tmp_path / "state").rglob("*.json")
               if "findings_only" in p.read_text()]
    assert entry["findings_only"] is True and entry["out_of_scope_heading"] == "범위 밖"
    # set explicitly, BENCHBOOK_HOOK_AGENTS still decides alone
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "benchbook-worker")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({**data, "agent_id": "other"})))
    hooks._main("subagent-stop", None)
    assert not [p for p in (tmp_path / "state").rglob("*.json") if "other" in p.read_text()]


# ---------------------------------------------------------------------- paths relative to the repository root


def _findings_only(cwd: Path, report: str) -> str:
    data = {**_event("subagent_stop_one_line.json", cwd), "last_assistant_message": report}
    return process("subagent-stop", data, accepted=True, findings_only=True)


def test_a_linked_worktree_path_is_relative_to_that_worktree(tmp_path: Path, code_project: str,
                                                             lead: Ledger) -> None:
    """(e): the session runs in the main checkout, the piece worked in a linked worktree of the same repository."""
    repo = _git_repo(tmp_path / "repo", code_project)
    wt = tmp_path / "repo-s1-w5"
    _git(repo, "worktree", "add", "-q", "-b", "w5", str(wt))
    inner = repo / ".claude" / "worktrees" / "w6"
    _git(repo, "worktree", "add", "-q", "-b", "w6", str(inner))
    assert _findings_only(repo, f"## 범위 밖\n- {wt}/docs/decisions.md:52의 결정 3이 코드와 다릅니다.\n"
                                f"- {inner}/src/app.py:3의 import가 순환합니다.\n") == "findings-only"
    rows = _findings(lead)
    assert [[t for t in r["tags"] if t.startswith("file:")] for r in rows] == [["file:docs/decisions.md"],
                                                                                 ["file:src/app.py"]]


def test_an_absolute_path_is_relative_to_the_repository_root(tmp_path: Path, code_project: str,
                                                             lead: Ledger) -> None:
    """(f): the session starts in a subfolder of the repository."""
    repo = _git_repo(tmp_path / "repo", code_project)
    sub = repo / "src" / "app"
    sub.mkdir(parents=True, exist_ok=True)
    assert _findings_only(sub, f"## 범위 밖\n- {repo}/src/app.py:3의 import가 순환합니다.\n") == "findings-only"
    [row] = _findings(lead)
    assert "file:src/app.py" in row["tags"]


# ---------------------------------------------------------------------- which reports are recorded


ELSEWHERE = "## 범위 밖\n- parts/ch05.html의 그림 번호가 본문과 다릅니다.\n- calc.py의 반올림이 교재 표와 다릅니다.\n"


def _hook_log() -> str:
    log = spooler._state_dir() / "hook.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("BENCHBOOK_PROJECT", raising=False)
    return tmp_path / "state"


def test_a_report_about_another_folder_records_nothing(tmp_path: Path, code_project: str, lead: Ledger,
                                                       state: Path) -> None:
    """(a): the session's folder is this repository, the subagent worked elsewhere and names files that are not
    here; no piece. Nothing recorded, one line in hook.log."""
    repo = _git_repo(tmp_path / "repo", code_project)
    assert _findings_only(repo, ELSEWHERE) == "findings-only"
    assert _findings(lead) == []
    assert lead.sql_internal("SELECT id FROM benchbook.sources WHERE project_id = %s", (lead.project_id,)) == []
    [line] = [x for x in _hook_log().splitlines() if "not captured" in x]
    assert line.endswith(f"subagent-stop: out-of-scope findings: not captured: report names no piece or file of "
                         f"{repo} (project {code_project}, agent_type implementer, session 5e5e-sess, 2 items)")


def test_a_report_with_a_piece_records_whatever_it_names(tmp_path: Path, code_project: str, lead: Ledger,
                                                         state: Path) -> None:
    """(b): the same report ending in DONE <sha>, the tip of a piece branch: recorded, tagged with the piece."""
    repo = _git_repo(tmp_path / "repo", code_project)
    _git(repo, "checkout", "-qb", "hook-piece")
    (repo / "src" / "piece.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "piece")
    sha = _git(repo, "rev-parse", "HEAD")
    assert _findings_only(repo, ELSEWHERE + f"\nDONE {sha}\n") == "findings-only"
    rows = _findings(lead)
    assert len(rows) == 2 and all("piece:hook-piece" in r["tags"] for r in rows)
    assert "file:parts/ch05.html" in rows[0]["tags"]  # a path not in the repository is still a tag
    assert "not captured" not in _hook_log()


@pytest.mark.parametrize(("names", "recorded"), [
    ("`src/app.py`의 import가 순환합니다.", True),  # (c): a file of the repository
    (f"{THUMB}:88의 회전이 빠집니다.", True),
    ("`docs/`의 목차가 오래됐습니다.", False),  # (d): a folder
    ("README.md의 설치 줄이 틀렸습니다.", False),  # (d): a bare name, although the file is at the root
    ("`src/nothere.py`가 필요합니다.", False),  # a path with a directory, not a file here
])
def test_without_a_piece_a_file_of_the_repository_decides(tmp_path: Path, code_project: str, lead: Ledger,
                                                          state: Path, names: str, recorded: bool) -> None:
    repo = _git_repo(tmp_path / "repo", code_project)
    assert (repo / "README.md").is_file() and (repo / "docs").is_dir()
    assert _findings_only(repo, f"## 범위 밖\n- {names}\n") == "findings-only"
    assert len(_findings(lead)) == (1 if recorded else 0)
    assert ("not captured" in _hook_log()) is not recorded


def test_outside_a_git_repository_only_a_piece_counts(tmp_path: Path, code_project: str, lead: Ledger,
                                                      state: Path) -> None:
    """(g): config.toml without a git repository: no path can be checked, so without a piece nothing is recorded."""
    folder = _repo(tmp_path / "folder", code_project, "범위 밖", git=False)
    (folder / "src").mkdir()
    (folder / "src" / "app.py").write_text("x\n", encoding="utf-8")
    assert _findings_only(folder, "## 범위 밖\n- `src/app.py`의 import가 순환합니다.\n") == "findings-only"
    assert _findings(lead) == []
    assert f"report names no piece or file of no git repository at {folder} (project" in _hook_log()


def test_a_session_that_named_its_project_records_without_the_check(tmp_path: Path, code_project: str,
                                                                    lead: Ledger, state: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """(h): BENCHBOOK_PROJECT names another project than the folder's config.toml (a book written from a folder of
    another repository): the folder says nothing about the work, so the findings are recorded there."""
    repo = _git_repo(tmp_path / "repo", "the-folders-project")
    monkeypatch.setenv("BENCHBOOK_PROJECT", code_project)
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "implementer")
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    data = {**_event("subagent_stop_one_line.json", repo), "last_assistant_message": ELSEWHERE}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    hooks.main("subagent-stop")
    spool = spooler._spool_dir()
    [entry] = [json.loads(p.read_text(encoding="utf-8")) for p in spool.glob("*.json")]
    assert entry["project"] == code_project and entry["project_from_env"] is True
    monkeypatch.delenv("BENCHBOOK_PROJECT")  # a replay from another shell keeps the run's decision
    assert spooler.replay_now(spool).captured == 1
    assert len(_findings(lead)) == 2
    # the variable naming the folder's own project is no other project
    monkeypatch.setenv("BENCHBOOK_PROJECT", "the-folders-project")
    assert config.load(repo).toml_project == config.load(repo).project == "the-folders-project"


def _transcript(path: Path, edits: list[tuple[str, str, bool]]) -> Path:
    """A subagent transcript with one tool call per (tool, file, failed)."""
    start = datetime.now(UTC) - timedelta(minutes=1)
    rows: list[dict[str, Any]] = []
    for i, (tool, file, failed) in enumerate(edits):
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        rows.append({"timestamp": (start + timedelta(seconds=2 * i)).isoformat(), "message": {"content": [
            {"type": "tool_use", "id": f"t{i}", "name": tool, "input": {key: file}}]}})
        result: dict[str, Any] = {"type": "tool_result", "tool_use_id": f"t{i}", "content": "ok"}
        if failed:
            result["is_error"] = True
        rows.append({"timestamp": (start + timedelta(seconds=2 * i + 1)).isoformat(),
                     "message": {"content": [result]}})
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return path


@pytest.mark.parametrize(("edits", "recorded"), [
    ([("Edit", "{repo}/README.md", False)], True),  # an edit names the file it changed: a bare name counts
    ([("Write", "{wt}/notes/new.md", False)], True),  # a new file in a linked worktree
    ([("NotebookEdit", "{repo}/nb/a.ipynb", False)], False),  # its input field is not documented
    ([("Edit", "{repo}/README.md", True)], False),  # a failed edit changed nothing
    ([("Edit", "{book}/parts/ch05.html", False)], False),  # another folder
    ([("Edit", "{repo}/.git/config", False)], False),
    ([("Read", "{repo}/README.md", False)], False),  # reading is not working here
])
def test_a_run_that_edited_a_file_of_the_repository_is_recorded(tmp_path: Path, code_project: str, lead: Ledger,
                                                                 state: Path, edits: list[tuple[str, str, bool]],
                                                                 recorded: bool) -> None:
    """(i): the transcript's successful edits tell where the subagent worked, whatever its report names."""
    repo = _git_repo(tmp_path / "repo", code_project)
    wt = tmp_path / "repo-w5"
    _git(repo, "worktree", "add", "-q", "-b", "w5", str(wt))
    names = {"repo": str(repo), "wt": str(wt), "book": str(tmp_path / "book")}
    transcript = _transcript(tmp_path / "agent.jsonl", [(t, f.format(**names), e) for t, f, e in edits])
    data = {**_event("subagent_stop_one_line.json", repo), "last_assistant_message": ELSEWHERE,
            "agent_transcript_path": str(transcript)}
    assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    assert len(_findings(lead)) == (2 if recorded else 0)


# ---------------------------------------------------------------------- items that only say there is nothing


@pytest.mark.parametrize(("item", "n"), [
    ("CSS와 shell 요청: 없습니다.", 0),
    ("CSS나 shell 변경 요청: 없음.", 0),
    ("다른 파일 변경 요청: 해당 없음", 0),
    ("추가로 확인할 것: none.", 0),
    ("`src/a.py:12`: 없음", 0),
    ("src/a.py:12: 없음", 0),
    ("CSS 요청：없습니다", 0),  # a full-width colon
    ("없음: 테스트가 깨진다", 1),
    ("A: 캐시가 만료되지 않습니다. B: 없음", 1),  # the label holds a finding
    ("Cache: none of the keys expire", 1),
])
def test_a_label_followed_by_nothing_is_not_a_finding(item: str, n: int) -> None:
    assert len(parse(f"## 범위 밖\n- {item}\n", "범위 밖")) == n


SHA40 = "cc9c923b" + "0" * 32


@pytest.mark.parametrize("head", ["## 범위 밖", "**범위 밖**", "**범위 밖:**", "### 범위 밖:"])
@pytest.mark.parametrize(("items", "expected"), [
    ("- 없음", []),
    ("없음", []),
    ("- `src/a.py`의 timeout 무시", ["`src/a.py`의 timeout 무시"]),
])
@pytest.mark.parametrize("tail", [f"piece: pc-switch-review1\nDONE {SHA40}", f"DONE {SHA40}",
                                  "piece: pc-switch-review1", f"Piece: x\nDONE {SHA40[:7]}",
                                  f"approach: cache-first\npiece: pc-switch-review1\nDONE {SHA40}"])
def test_completion_lines_end_the_section(head: str, items: str, expected: list[str], tail: str) -> None:
    """The field report (2026-12-19): "- 없음" with piece: and DONE right under it, no blank line, was the finding
    "없음 piece: pc-switch-review1 DONE <sha>". The lines the hook reads the completion from end the section."""
    report = f"작업 끝.\n\n{head}\n{items}\n{tail}\n"
    assert [f.text for f in parse(report, "범위 밖")] == expected
    english = report.replace(head.strip("#*: "), "Out of scope").replace("없음", "none")
    assert [f.text for f in parse(english, "Out of scope")] == expected


@pytest.mark.parametrize("gap", ["", "\n"])
def test_a_piece_line_inside_an_item_is_part_of_it(gap: str) -> None:
    """Review of PR #74 (P2): an indented `piece: stale-piece` in the first item's description ended the section, so
    the second finding before the real footer was lost. Only a line no deeper than the section's items ends it."""
    report = (f"## 범위 밖\n- `src/a.py`의 timeout 무시\n{gap}  piece: stale-piece 에서 옮겨 온 코드\n"
              f"  piece: stale-piece\n- `src/b.py` 캐시 누락\npiece: real-piece\nDONE {SHA40}\n")
    found = parse(report, "범위 밖")
    assert [f.file for f in found] == ["src/a.py", "src/b.py"]
    assert found[1].text == "`src/b.py` 캐시 누락"
    assert "piece: stale-piece" in found[0].text + found[0].details


def test_finding_add_drops_a_label_followed_by_nothing(lead: Ledger) -> None:
    assert findings.record_noted(lead, "CSS와 shell 요청: 없습니다.", []).claims == ()
    assert findings.record_noted(lead, "없음: 테스트가 깨진다", []).new == 1


def test_review_cases_of_the_capture_decision(tmp_path: Path, code_project: str, lead: Ledger, state: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of the branch: a session folder reached through a symlink, a path relative to the session's subfolder,
    and an absolute path to a file at the repository root all name a file of this repository."""
    repo = _git_repo(tmp_path / "repo", code_project)
    (tmp_path / "link").symlink_to(repo)
    (repo / "services" / "api" / "handlers").mkdir(parents=True)
    (repo / "services" / "api" / "handlers" / "auth.py").write_text("x\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("x\n", encoding="utf-8")
    link = tmp_path / "link"
    cases = [(link, f"{link}/src/app.py:3의 import가 순환합니다.", "file:src/app.py"),
             (repo / "services" / "api", "handlers/auth.py의 토큰 검사가 빠졌습니다.",
              "file:services/api/handlers/auth.py"),
             (repo, f"{repo}/pyproject.toml:14의 psycopg 고정이 오래됐습니다.", "file:pyproject.toml")]
    for cwd, item, tag in cases:
        assert _findings_only(cwd, f"## 범위 밖\n- {item}\n") == "findings-only"
        assert any(tag in r["tags"] for r in _findings(lead)), (cwd, item)
    assert "not captured" not in _hook_log()


@pytest.mark.parametrize(("same_project", "replay_override", "expected"), [
    (True, False, 2), (False, False, 0), (False, True, 2),
])
def test_an_entry_queued_before_the_flag_requires_a_known_project_scope(tmp_path: Path, code_project: str,
                                                                        lead: Ledger, state: Path,
                                                                        monkeypatch: pytest.MonkeyPatch,
                                                                        same_project: bool, replay_override: bool,
                                                                        expected: int) -> None:
    """The working config may have changed since a legacy entry was queued. A mismatch alone proves no override."""
    repo = _git_repo(tmp_path / "repo", code_project if same_project else "the-folders-project")
    (repo / "parts").mkdir()
    (repo / "parts" / "ch05.html").write_text("x\n", encoding="utf-8")
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    data = {**_event("subagent_stop_one_line.json", repo), "last_assistant_message": ELSEWHERE}
    spooler._write_spool(spool, {"event": "subagent-stop", "project": code_project, "data": data,
                                 "accepted": True, "findings_only": True, "out_of_scope_heading": "범위 밖"})
    if replay_override:
        monkeypatch.setenv("BENCHBOOK_PROJECT", code_project)
    assert spooler.replay_now(spool).ok
    assert len(_findings(lead)) == expected


# ---------------------------------------------------------------------- second review of PR #66


def test_a_nested_repository_or_an_outside_symlink_is_not_this_repository(tmp_path: Path, code_project: str,
                                                                         lead: Ledger, state: Path) -> None:
    """A separate repository inside the checkout (repo/vendor/book) and a symlink to a folder outside it
    (repo/external) are not this repository: naming or editing their files records nothing."""
    repo = _git_repo(tmp_path / "repo", code_project)
    book = repo / "vendor" / "book"
    (book / "parts").mkdir(parents=True)
    _git(book, "init", "-q")
    (book / "parts" / "ch05.html").write_text("x\n", encoding="utf-8")
    outside = tmp_path / "outside"
    (outside / "notes").mkdir(parents=True)
    (outside / "notes" / "ai.md").write_text("x\n", encoding="utf-8")
    (repo / "external").symlink_to(outside)
    for item in (f"{book}/parts/ch05.html의 그림 번호가 다릅니다.",
                 "vendor/book/parts/ch05.html의 그림 번호가 다릅니다.",
                 f"{repo}/external/notes/ai.md의 표가 틀렸습니다.", "external/notes/ai.md의 표가 틀렸습니다."):
        assert _findings_only(repo, f"## 범위 밖\n- {item}\n") == "findings-only"
    for edited in (book / "parts" / "ch05.html", repo / "external" / "notes" / "ai.md"):
        transcript = _transcript(tmp_path / "agent.jsonl", [("Edit", str(edited), False)])
        data = {**_event("subagent_stop_one_line.json", repo), "last_assistant_message": ELSEWHERE,
                "agent_transcript_path": str(transcript)}
        assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    assert _findings(lead) == []


def test_a_path_relative_to_the_session_folder_is_tagged_from_the_root(tmp_path: Path, code_project: str,
                                                                       lead: Ledger, state: Path) -> None:
    """A finding reported from repo/services/api as handlers/auth.py is tagged services/api/handlers/auth.py, so a
    brief scoped to file:services/api/ shows it."""
    repo = _git_repo(tmp_path / "repo", code_project)
    api = repo / "services" / "api"
    (api / "handlers").mkdir(parents=True)
    (api / "handlers" / "auth.py").write_text("x\n", encoding="utf-8")
    assert _findings_only(api, "## 범위 밖\n- handlers/auth.py의 토큰 검사가 빠졌습니다.\n") == "findings-only"
    [row] = _findings(lead)
    auth = "services/api/handlers/auth.py"
    assert f"file:{auth}" in row["tags"] and row["payload"]["file"] == auth
    assert "토큰 검사" in compile_brief(lead, None, 2000, log=False, tags=["file:services/api/"])


def test_a_worktree_file_counts_whatever_order_the_paths_come_in(tmp_path: Path, code_project: str, lead: Ledger,
                                                                 state: Path) -> None:
    """A file only in a linked worktree, named first relative and then absolute, still counts."""
    repo = _git_repo(tmp_path / "repo", code_project)
    wt = tmp_path / "repo-w5"
    _git(repo, "worktree", "add", "-q", "-b", "w5", str(wt))
    (wt / "docs" / "design.md").write_text("x\n", encoding="utf-8")
    assert not (repo / "docs" / "design.md").exists()
    item = f"docs/design.md와 {wt}/docs/design.md의 절이 어긋납니다."
    assert _findings_only(repo, f"## 범위 밖\n- {item}\n") == "findings-only"
    [row] = _findings(lead)
    assert "file:docs/design.md" in row["tags"]


def test_an_old_entry_whose_config_toml_is_gone_is_still_checked(tmp_path: Path, code_project: str, lead: Ledger,
                                                                state: Path) -> None:
    """An entry queued before the flag, replayed after config.toml was removed: nothing says the session named
    another project, so the report is checked."""
    repo = _git_repo(tmp_path / "repo", code_project)
    (repo / ".benchbook" / "config.toml").unlink()
    spool = spooler._spool_dir()
    spool.mkdir(parents=True)
    data = {**_event("subagent_stop_one_line.json", repo), "last_assistant_message": ELSEWHERE}
    spooler._write_spool(spool, {"event": "subagent-stop", "project": code_project, "data": data,
                                 "accepted": True, "findings_only": True, "out_of_scope_heading": "범위 밖"})
    assert spooler.replay_now(spool).ok
    assert _findings(lead) == [] and "not captured" in _hook_log()


# ---------------------------------------------------------------------- third review of PR #66


def test_the_repository_checked_is_the_one_of_the_projects_config(tmp_path: Path, code_project: str,
                                                                  lead: Ledger, state: Path) -> None:
    """A separate repository without a config.toml inside the project's checkout (outer/vendor/book): the session
    started there takes outer's project, so its files are not the project's repository."""
    outer = _git_repo(tmp_path / "outer", code_project)
    book = outer / "vendor" / "book"
    (book / "parts").mkdir(parents=True)
    _git(book, "init", "-q")
    (book / "parts" / "ch05.html").write_text("x\n", encoding="utf-8")
    assert config.load(book).project == code_project
    for item in ("parts/ch05.html의 그림 번호가 다릅니다.", f"{book}/parts/ch05.html의 그림 번호가 다릅니다."):
        assert _findings_only(book, f"## 범위 밖\n- {item}\n") == "findings-only"
    transcript = _transcript(tmp_path / "agent.jsonl", [("Edit", str(book / "parts" / "ch05.html"), False)])
    data = {**_event("subagent_stop_one_line.json", book), "last_assistant_message": ELSEWHERE,
            "agent_transcript_path": str(transcript)}
    assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    assert _findings(lead) == []
    assert f"report names no piece or file of {outer} (project" in _hook_log()
    # the project's own files still count from there
    assert _findings_only(book, f"## 범위 밖\n- {outer}/src/app.py:3의 import가 순환합니다.\n") == "findings-only"
    assert len(_findings(lead)) == 1


def test_a_cwd_symlink_into_another_repository_checks_that_repository(tmp_path: Path, code_project: str,
                                                                      lead: Ledger, state: Path) -> None:
    """The session starts at shop/link, a symlink into the project's repository: the shop repository the path
    passes through is not checked, only spellings that resolve to a working tree of the project's repository."""
    repo = _git_repo(tmp_path / "repo", code_project)
    shop = tmp_path / "shop"
    (shop / "src").mkdir(parents=True)
    _git(shop, "init", "-q")
    (shop / "src" / "x.py").write_text("x\n", encoding="utf-8")
    (shop / "link").symlink_to(repo / "src")
    (shop / "whole").symlink_to(repo)
    cwd = shop / "link"
    assert _findings_only(cwd, f"## 범위 밖\n- {shop}/src/x.py:3의 타입이 틀렸습니다.\n") == "findings-only"
    assert _findings(lead) == []
    assert _findings_only(shop / "whole", f"## 범위 밖\n- {shop}/whole/src/app.py:3의 import가 순환합니다.\n") \
        == "findings-only"
    [row] = _findings(lead)
    assert "file:src/app.py" in row["tags"]


def test_the_tag_names_the_file_the_check_found(tmp_path: Path, code_project: str, lead: Ledger,
                                                state: Path) -> None:
    """a/f.py is a folder at the root and a file in the session's folder: the finding is tagged with the file. A
    name that is a file both in the session's folder and in a linked worktree keeps both tags."""
    repo = _git_repo(tmp_path / "repo", code_project)
    api = repo / "services" / "api"
    (repo / "a" / "f.py").mkdir(parents=True)
    (api / "a").mkdir(parents=True)
    (api / "a" / "f.py").write_text("x\n", encoding="utf-8")
    assert _findings_only(api, "## 범위 밖\n- a/f.py의 반환값이 틀렸습니다.\n") == "findings-only"
    [row] = _findings(lead)
    assert "file:services/api/a/f.py" in row["tags"] and "file:a/f.py" not in row["tags"]
    wt = tmp_path / "repo-w5"
    _git(repo, "worktree", "add", "-q", "-b", "w5", str(wt))
    (api / "handlers").mkdir()
    (api / "handlers" / "auth.py").write_text("x\n", encoding="utf-8")
    (wt / "handlers").mkdir()
    (wt / "handlers" / "auth.py").write_text("x\n", encoding="utf-8")
    item = f"handlers/auth.py와 {wt}/handlers/auth.py의 검사가 다릅니다."
    assert _findings_only(api, f"## 범위 밖\n- {item}\n") == "findings-only"
    row = next(r for r in _findings(lead) if "검사가 다릅니다" in r["statement"])
    assert {"file:services/api/handlers/auth.py", "file:handlers/auth.py"} <= set(row["tags"])


def _queue_finding_report(cwd: Path, report: str, monkeypatch: pytest.MonkeyPatch) -> None:
    data = {**_event("subagent_stop_one_line.json", cwd), "last_assistant_message": report}
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "implementer")
    monkeypatch.setattr(hooks, "_start_processor", lambda spool: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    hooks.main("subagent-stop")


@pytest.mark.parametrize("change", ["delete", "replace", "add near cwd"])
def test_replaying_findings_keeps_the_repository_selected_at_enqueue(tmp_path: Path, code_project: str,
                                                                     lead: Ledger, state: Path,
                                                                     monkeypatch: pytest.MonkeyPatch,
                                                                     change: str) -> None:
    """The queued project and repository stay paired when the config disappears or changes before processing."""
    outer = _git_repo(tmp_path / "outer", code_project)
    book = outer / "vendor" / "book"
    (book / "parts").mkdir(parents=True)
    _git(book, "init", "-q")
    (book / "parts" / "ch05.html").write_text("x\n", encoding="utf-8")
    _queue_finding_report(book, ELSEWHERE, monkeypatch)
    _queue_finding_report(book, f"## 범위 밖\n- {outer}/src/app.py의 결과가 다릅니다.\n", monkeypatch)
    spool = spooler._spool_dir()
    assert len(list(spool.glob("*.json"))) == 2
    if change == "delete":
        (outer / ".benchbook" / "config.toml").unlink()
    else:
        write_config(book if change == "add near cwd" else outer, "different-project")
    assert spooler.replay_now(spool).ok
    [row] = _findings(lead)
    assert row["payload"]["file"] == "src/app.py"
    assert f"report names no piece or file of {outer} (project" in _hook_log()


def test_replay_checks_the_current_worktrees_of_the_queued_repository(tmp_path: Path, code_project: str,
                                                                     lead: Ledger, state: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _git_repo(tmp_path / "repo", code_project)
    worktree = tmp_path / "worktree"
    file = worktree / "docs" / "design.md"
    _queue_finding_report(repo, f"## 범위 밖\n- {file}의 결과가 다릅니다.\n", monkeypatch)
    _git(repo, "worktree", "add", "-q", "-b", "w5", str(worktree))
    file.write_text("x\n", encoding="utf-8")
    assert spooler.replay_now(spooler._spool_dir()).ok
    [row] = _findings(lead)
    assert row["payload"]["file"] == "docs/design.md"


def test_a_stale_linked_worktree_registration_does_not_own_the_new_checkout(tmp_path: Path, code_project: str,
                                                                         lead: Ledger, state: Path) -> None:
    """Git's registration can keep the old pathname after a worktree is moved outside `git worktree move`."""
    repo = _git_repo(tmp_path / "repo", code_project)
    worktree = tmp_path / "worktree"
    _git(repo, "worktree", "add", "-q", "-b", "w5", str(worktree))
    worktree.rename(tmp_path / "moved")
    (worktree / "src").mkdir(parents=True)
    _git(worktree, "init", "-q")
    foreign = worktree / "src" / "foreign.py"
    foreign.write_text("x\n", encoding="utf-8")
    assert f"worktree {worktree}" in _git(repo, "worktree", "list", "--porcelain")
    assert _findings_only(repo, f"## 범위 밖\n- {foreign}의 결과가 다릅니다.\n") == "findings-only"
    transcript = _transcript(tmp_path / "agent.jsonl", [("Edit", str(foreign), False)])
    data = {**_event("subagent_stop_one_line.json", repo), "last_assistant_message": ELSEWHERE,
            "agent_transcript_path": str(transcript)}
    assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    assert _findings(lead) == []


def test_an_absolute_path_through_a_symlink_to_a_repository_subfolder_counts(tmp_path: Path, code_project: str,
                                                                           lead: Ledger, state: Path) -> None:
    repo = _git_repo(tmp_path / "repo", code_project)
    subfolder_alias = tmp_path / "source"
    subfolder_alias.symlink_to(repo / "src")
    file = subfolder_alias / "app.py"
    assert _findings_only(subfolder_alias, f"## 범위 밖\n- {file}의 결과가 다릅니다.\n") == "findings-only"
    [row] = _findings(lead)
    assert row["payload"]["file"] == "src/app.py"
    transcript = _transcript(tmp_path / "agent.jsonl", [("Edit", str(file), False)])
    data = {**_event("subagent_stop_one_line.json", subfolder_alias), "last_assistant_message": ELSEWHERE,
            "agent_transcript_path": str(transcript)}
    assert process("subagent-stop", data, accepted=True, findings_only=True) == "findings-only"
    assert len(_findings(lead)) == 3


def test_a_foreign_root_file_does_not_shadow_an_owned_session_file(tmp_path: Path, code_project: str,
                                                                  lead: Ledger, state: Path) -> None:
    repo = _git_repo(tmp_path / "repo", code_project)
    foreign = tmp_path / "outside"
    foreign.mkdir()
    _git(foreign, "init", "-q")
    (foreign / "auth.py").write_text("x\n", encoding="utf-8")
    (repo / "handlers").symlink_to(foreign)
    api = repo / "services" / "api"
    (api / "handlers").mkdir(parents=True)
    (api / "handlers" / "auth.py").write_text("x\n", encoding="utf-8")
    assert _findings_only(api, "## 범위 밖\n- handlers/auth.py의 토큰 검사가 빠졌습니다.\n") == "findings-only"
    [row] = _findings(lead)
    auth = "services/api/handlers/auth.py"
    assert row["payload"]["file"] == auth and "file:handlers/auth.py" not in row["tags"]
    assert "토큰 검사" in compile_brief(lead, None, 2000, log=False, tags=["file:services/api/"])


# ---------------------------------------------------------------------- fourth review of PR #66


def _queue_from(cwd: Path, report: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The hook queues a findings-only report from cwd and returns the spool, without processing it."""
    monkeypatch.setenv("BENCHBOOK_HOOK_AGENTS", "implementer")
    monkeypatch.setattr(hooks.subprocess, "Popen", lambda *a, **k: None)
    data = {**_event("subagent_stop_one_line.json", cwd), "last_assistant_message": report}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    hooks.main("subagent-stop")
    return spooler._spool_dir()


@pytest.mark.parametrize("change", ["outer-config-removed", "inner-config-added", "old-entry-outer-config-removed",
                                    "old-entry-inner-config-added"])
def test_the_scope_is_fixed_when_the_report_is_queued(tmp_path: Path, code_project: str, lead: Ledger, state: Path,
                                                      monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    """A report queued from outer/vendor/book (a nested repository taking outer's project) and replayed after the
    configuration changed is still checked against outer: the queue keeps the scope with the project. An entry an
    earlier release queued, without the scope, counts file evidence only while the folder's config.toml still names
    its project."""
    outer = _git_repo(tmp_path / "outer", code_project)
    book = outer / "vendor" / "book"
    (book / "parts").mkdir(parents=True)
    _git(book, "init", "-q")
    (book / "parts" / "ch05.html").write_text("x\n", encoding="utf-8")
    spool = _queue_from(book, "## 범위 밖\n- parts/ch05.html의 그림 번호가 다릅니다.\n", monkeypatch)
    [path] = spool.glob("*.json")
    entry = json.loads(path.read_text(encoding="utf-8"))
    assert entry["project"] == code_project and entry["scope"]["root"] == str(outer)
    if change.startswith("old-entry"):
        del entry["scope"], entry["project_from_env"]
        path.write_text(json.dumps(entry), encoding="utf-8")
    if change.endswith("outer-config-removed"):
        (outer / ".benchbook" / "config.toml").unlink()
    else:
        write_config(book, "the-books-project")
        with (book / ".benchbook" / "config.toml").open("a", encoding="utf-8") as f:
            f.write('\n[report]\nout_of_scope_heading = "범위 밖"\n')
    monkeypatch.delenv("BENCHBOOK_HOOK_AGENTS")
    assert spooler.replay_now(spool).ok
    assert _findings(lead) == []
