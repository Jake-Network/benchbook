"""`benchbook report` (report.py): one scope as Markdown or offline HTML, only the allowed fields, never over an
existing file by accident; the same numbers and ids as status and the viewer."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from benchbook import Ledger
from benchbook import report as reports
from benchbook.core import results
from benchbook.core.ids import short
from benchbook.errors import BenchbookError
from benchbook.web.app import create_app

from .conftest import make_project
from .test_results import AB


def cli(db_url: str, pid: str, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "BENCHBOOK_DATABASE_URL": db_url, "BENCHBOOK_PROJECT": pid}
    return subprocess.run([sys.executable, "-m", "benchbook.cli", *args], capture_output=True, text=True, cwd=cwd,
                          env=env, timeout=60)


def test_status_viewer_and_both_reports_agree(db_url: str, tmp_path: Path) -> None:
    ab = AB(db_url)
    r = cli(db_url, ab.pid, tmp_path, "--json", "status")
    (s,) = json.loads(r.stdout)["results"]["scopes"]
    for fmt in ("markdown", "html"):
        r = cli(db_url, ab.pid, tmp_path, "--json", "report", "--format", fmt, "--output", f"r.{fmt}")
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["scope"] == "split=dev"
    md, html = (tmp_path / "r.markdown").read_text(), (tmp_path / "r.html").read_text()
    with TestClient(create_app(ab.pid, with_mcp=False), base_url="http://127.0.0.1:7466") as client:
        page = client.get("/").text
    v, b = s["best_verified"], s["best_observed"]
    for text in (md, html, page):
        for needle in (b["id"], v["claim"], v["decision"], "0.95", "0.79", "0.785", "0.665", "inconclusive"):
            assert needle in text, needle
    assert "| Best verified improvement | 0.79 |" in md and "| Next run compared with | 0.95 |" in md
    assert "Simulation" not in md  # only the demo is a simulation


def test_a_report_is_a_record_of_its_moment(db_url: str, tmp_path: Path) -> None:
    ab = AB(db_url)
    assert cli(db_url, ab.pid, tmp_path, "report", "-o", "before.md").returncode == 0
    before = (tmp_path / "before.md").read_text()
    ab.lead.decide(ab.base, "invalidated", "human", "wrong data")
    assert cli(db_url, ab.pid, tmp_path, "report", "-o", "after.md").returncode == 0
    assert (tmp_path / "before.md").read_text() == before and "| Best verified improvement | 0.79 |" in before
    assert "nothing verified by rerun against a baseline yet" in (tmp_path / "after.md").read_text()


def test_nothing_secret_or_local_leaks_and_user_text_is_escaped(db_url: str, tmp_path: Path) -> None:
    pid = make_project(db_url, epsilon=0.0)
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    w1, w2 = lead.as_agent("w1"), lead.as_agent("w2")
    base = w1.record_experiment({"m": "base"}, {"score": 0.1}, seed=0, notes="NOTE-MARKER").id
    cfg = {"m": "x", "api_key": "sk-SECRET-MARKER", "data": "/home/alice/private/data.csv",
           "db": "postgresql://bob:PW-MARKER@db.internal/prod", "win": "C:\\Users\\carol\\x.csv",
           "prompt": "PROMPT-MARKER", "env": {"DB_URL": "postgresql://internal/PRIVATE-MARKER",
                                             "VAR": "CONFIG-ENV-MARKER"}, "args": ["ARG-MARKER"]}
    ids = [w.record_experiment(cfg, {"score": 0.9, "extra_metric": 42}, seed=s, code_ref="/Users/dave/repo@abc",
                               notes="NOTE-MARKER", trace_ref={"t": "TRACE-MARKER"}).id
           for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    statement = ("<script>alert(1)</script> | pipe *bold* [x](http://127.0.0.1:7466/) from "
                 "/home/alice/notes and https://bob:PW-MARKER@example.org/file")
    c = w1.propose_claim("observation", statement, evidence=[(ids[0], "supports")]).id
    lead.decide(c, "supported", "metric", "first\nline /Users/erin/log.txt", ids[:1])
    lead.decide(c, "verified", "rerun", "three", ids, baseline_ids=[base])
    env_secret = "postgresql://ENV-MARKER@example"
    os.environ["BENCHBOOK_REPORT_TEST_SECRET"] = env_secret
    try:
        res = results.summarize(lead, chart=True)
        md = reports.render(res, res.scopes[0], "markdown")
        html = reports.render(res, res.scopes[0], "html")
    finally:
        del os.environ["BENCHBOOK_REPORT_TEST_SECRET"]
    for text in (md, html):
        for leak in ("SECRET-MARKER", "/home/alice", "PW-MARKER", "/Users/dave", "carol", "/Users/erin",
                     "NOTE-MARKER", "TRACE-MARKER", "extra_metric", "ENV-MARKER", "PROMPT-MARKER",
                     "PRIVATE-MARKER", "ARG-MARKER", db_url, "127.0.0.1:7466"):
            assert leak not in text, leak
        assert "(path)" in text and "(url with credentials)" in text
        assert "(local URL)" in text
    assert "\\<script\\>" in md and "\\| pipe \\*bold\\*" in md
    assert re.search(r"(?<!\\)<script", md) is None and "<script" not in html
    assert "&lt;script&gt;" in html
    assert re.search(r"<(script|img|iframe|link)\b", html) is None
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    table_rows = [line for line in md.splitlines() if line.startswith("| `c:")]
    assert all(line.count(" | ") == 4 for line in table_rows)  # an escaped | does not add a column


def test_files_are_never_replaced_by_accident(db_url: str, tmp_path: Path) -> None:
    ab = AB(db_url)
    out = tmp_path / "r.md"
    out.write_text("mine")
    r = cli(db_url, ab.pid, tmp_path, "report", "-o", "r.md")
    assert r.returncode == 1 and "--force" in r.stderr and out.read_text() == "mine"
    assert cli(db_url, ab.pid, tmp_path, "report", "-o", "r.md", "--force").returncode == 0
    assert out.read_text().startswith("# benchbook results")
    r = cli(db_url, ab.pid, tmp_path, "report", "-o", "r.txt")
    assert r.returncode == 1 and ".md or .html" in r.stderr and not (tmp_path / "r.txt").exists()
    r = cli(db_url, ab.pid, tmp_path, "report", "-o", "nowhere/r.md")
    assert r.returncode == 1 and not (tmp_path / "nowhere").exists()


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a folder the user cannot write")
def test_a_failed_write_keeps_the_old_file(db_url: str, tmp_path: Path) -> None:
    ab = AB(db_url)
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "r.html").write_text("old")
    locked.chmod(0o500)
    try:
        r = cli(db_url, ab.pid, tmp_path, "report", "-o", "locked/r.html", "--force")
        assert r.returncode != 0
        assert (locked / "r.html").read_text() == "old" and sorted(p.name for p in locked.iterdir()) == ["r.html"]
    finally:
        locked.chmod(0o700)


def test_several_partitions_need_one_named(db_url: str, tmp_path: Path) -> None:
    pid = make_project(db_url, settings={"partition_key": "split"})
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment({"split": "dev"}, {"score": 0.5}, seed=0)
    w.record_experiment({"split": "holdout"}, {"score": 0.4}, seed=0)
    r = cli(db_url, pid, tmp_path, "report", "-o", "r.html")
    assert r.returncode == 1 and "--partition" in r.stderr and not (tmp_path / "r.html").exists()
    r = cli(db_url, pid, tmp_path, "report", "-o", "r.html", "--partition", "hold")
    assert r.returncode == 1 and "no partition 'hold'" in r.stderr and not (tmp_path / "r.html").exists()
    r = cli(db_url, pid, tmp_path, "report", "-o", "r.html", "--partition", "holdout")
    assert r.returncode == 0 and "Scope" not in r.stderr
    text = (tmp_path / "r.html").read_text()
    assert "split=holdout" in text and ">0.4<" in text and "0.5" not in text.split("Limits")[0].split("</h1>")[1]


def test_demo_writes_its_report_before_the_ledger_goes(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BENCHBOOK_", "PG"))}
    r = subprocess.run([sys.executable, "-m", "benchbook.cli", "--json", "demo", "--report", "demo.html"],
                       capture_output=True, text=True, cwd=tmp_path, env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["report"] == str(tmp_path / "demo.html")
    html = (tmp_path / "demo.html").read_text()
    assert "Simulation · scripted workers · no model calls" in html and "0.95" in html and "0.785" in html
    assert "<svg" in html
    r = subprocess.run([sys.executable, "-m", "benchbook.cli", "demo", "--report", "demo.html"],
                       capture_output=True, text=True, cwd=tmp_path, env=env, timeout=120)
    assert r.returncode == 1 and "exists" in r.stderr and r.stdout == ""  # refused before anything ran
    assert short("claim", "0" * 32) == "c:00000000"


def test_partition_labels_are_scrubbed_and_config_is_omitted(db_url: str) -> None:
    """Review of the work order: the HTML report wrote the scope label unfiltered, and secrets under nested or
    differently named keys went through."""
    pid = make_project(db_url, epsilon=0.0, settings={"partition_key": "dataset"})
    lead = Ledger.open(project=pid, agent="lead", database_url=db_url)
    w1, w2 = lead.as_agent("w1"), lead.as_agent("w2")
    part = "/home/alice/corpora/train.jsonl"
    base = w1.record_experiment({"dataset": part, "m": "b"}, {"score": 0.1}, seed=0).id
    cfg = {"dataset": part, "m": "x", "keyword": "visible", "hf_key": "hf_TOP-MARKER", "access_key": "AK-MARKER",
           "llm": {"model": "m", "api_key": "sk-NESTED-MARKER", "opts": [{"token": "T-MARKER"}]}}
    ids = [w.record_experiment(cfg, {"score": 0.9}, seed=s, code_ref="abcdef012345").id
           for w, s in ((w1, 0), (w2, 1), (w2, 2))]
    c = w1.propose_claim("observation", "x beats b", evidence=[(ids[0], "supports")]).id
    lead.decide(c, "supported", "metric", "first", ids[:1])
    lead.decide(c, "verified", "rerun", "three", ids, baseline_ids=[base])
    res = results.summarize(lead, chart=True)
    for text in (reports.render(res, res.scopes[0], "markdown"), reports.render(res, res.scopes[0], "html")):
        for leak in ("/home/alice", "NESTED-MARKER", "T-MARKER", "TOP-MARKER", "AK-MARKER"):
            assert leak not in text, leak
        assert "visible" not in text and "abcdef012345" in text


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_report_write_keeps_private_permissions(tmp_path: Path) -> None:
    target = tmp_path / "report.md"
    reports.write(target, "new", force=False)
    assert target.stat().st_mode & 0o777 == 0o600
    target.chmod(0o400)
    reports.write(target, "replacement", force=True)
    assert target.read_text() == "replacement" and target.stat().st_mode & 0o777 == 0o400


def test_report_never_follows_a_symlink_even_with_force(tmp_path: Path) -> None:
    target = tmp_path / "report.md"
    original = tmp_path / "important"
    target.symlink_to(original)
    for force in (False, True):
        with pytest.raises(BenchbookError, match="not a regular file"):
            reports.write(target, "new", force=force)
    assert target.is_symlink() and not original.exists()


def test_report_never_overwrites_a_concurrent_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "report.md"
    link = os.link

    def race(src: str, dst: Path) -> None:
        target.write_text("other writer")
        link(src, dst)

    monkeypatch.setattr(os, "link", race)
    with pytest.raises(BenchbookError, match="--force"):
        reports.write(target, "new", force=False)
    assert target.read_text() == "other writer"
    assert list(tmp_path.iterdir()) == [target]
