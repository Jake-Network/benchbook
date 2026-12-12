"""Viewer pages render with live data; the HTTP MCP endpoint is mounted."""
from __future__ import annotations

import asyncio

import pytest
from starlette.testclient import TestClient

from benchbook import Ledger
from benchbook.db.conn import notification_channel
from benchbook.errors import BenchbookError
from benchbook.web.app import NotifyHub, allowed_hosts, create_app
from tests.conftest import make_project
from tests.test_code_brief import _verify, agent, attempt
from tests.test_results import AB

MCP_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def test_pages(lead: Ledger, worker: Ledger) -> None:
    [tid] = lead.create_tasks([{"title": "Try hex", "tags": ["init"]}])
    worker.next_task()
    e = worker.record_experiment({"init": "hex"}, {"score": 2.5}, task_id=tid, notes="good")
    c = worker.propose_claim("hypothesis", "hex wins", evidence=[(e.id, "supports")])  # type: ignore[list-item]
    lead.decide(c.id, "supported", "metric", "measured", [e.id])  # type: ignore[list-item]
    app = create_app(lead.project_id, with_mcp=True)
    with TestClient(app, base_url="http://127.0.0.1:7466") as client:  # MCP checks the Host header
        r = client.get("/")
        assert r.status_code == 200 and "2.5" in r.text and "Best observed" in r.text
        assert client.get("/api/progress").json()["best"] == [2.5]
        r = client.get("/experiments?outcome=improved")
        assert r.status_code == 200 and f"e:{str(e.id)[:8]}" in r.text
        assert "hex wins" in client.get("/claims").text
        assert "Try hex" in client.get("/tasks").text
        r = client.get(f"/r/c:{str(c.id)[:8]}")
        assert r.status_code == 200 and "supports" in r.text
        bad_record = client.get("/r/invalid&record")
        assert bad_record.status_code == 404
        assert bad_record.headers["content-type"] == "text/plain; charset=utf-8"
        assert "invalid&record" in bad_record.text
        part = client.get("/claims?partial=1", headers={"HX-Request": "true"})
        assert "<html" not in part.text and 'id="content"' in part.text
        assert client.get("/static/htmx.min.js").status_code == 200
        init = client.post("/mcp", json=MCP_INIT, headers=MCP_HEADERS)
        assert init.status_code == 200 and "benchbook" in init.text


def test_code_project_overview_shows_pieces_as_status_does(db_url: str) -> None:
    """The README demo's state (2026-12-07): one DONE refuted by a failing re-run. The overview showed the experiment
    dashboard (0 verified, 0 refuted, GPU minutes saved) and the failing run as "improved", the outcome the ledger
    stores for a first scored run; benchbook status said 1 rerun mismatch."""
    from benchbook.code import status as code_status
    from benchbook.packs import load_pack

    defaults = load_pack("code").project_defaults
    name = make_project(db_url, metric=defaults["metric"], direction=defaults["direction"], pack="code",
                        settings=dict(defaults["settings"]))
    impl, lead = agent(db_url, name, "impl-1"), agent(db_url, name, "lead", "harness")
    sha = "7e3e2268" + "0" * 32
    done = impl.propose_claim("completion", f"feature is complete at {sha[:12]}",
                              payload={"piece": "feature", "commit": sha}, tags=["piece:feature", f"commit:{sha}"])
    signature = "unit:tests.test_calc::test_mul_zero:AssertionError"
    run = lead.record_experiment(  # as check verify records its re-run (checks/verify.py Verification.metrics)
        {"piece": "feature", "checks": ["unit"]},
        {"checks_passed": 0, "checks_total": 1, "checks": {"unit": "fail"}, "checks_declared": ["unit"],
         "failure_signature": signature, "guard_touched": False, "checks_changed": False, "guard_weakened": False},
        code_ref=sha, notes="check verify: base main")
    lead.link(run.id, "refutes", done.id)
    # a newer pass in the implementer's own checkout decides nothing and does not hide the refuting re-run
    attempt(impl, "feature", status="ok", sha=sha)
    _verify(db_url, name, "other", "1" * 40)
    impl.propose_claim("completion", "untested is complete", payload={"piece": "untested", "commit": "2" * 40})
    [row] = lead.sql_internal("SELECT outcome FROM benchbook.experiments WHERE id = %s", (run.id,))
    assert row["outcome"] == "improved"  # what the page must not repeat
    assert code_status.counts(lead) == {"verified": 1, "rerun_undecided": 0, "reported_only": 1, "rerun_mismatch": 1,
                                        "open_findings": 0}

    with TestClient(create_app(name, with_mcp=False), base_url="http://127.0.0.1:7466") as client:
        page = client.get("/").text
        runs = client.get("/experiments").text
        record = client.get(f"/r/e:{str(run.id)[:8]}").text
        assert client.get("/lineage").status_code == 404
        filtered = client.get("/experiments?outcome=improved").text
    for label, n in (("verified", 1), ("re-run not decided", 0), ("reported only", 1), ("rerun mismatch", 1)):
        assert f'<div class="k">{label}</div><div class="v">{n}</div>' in page
    for experiment_only in ("improved", "GPU", "replication", "best-so-far", "Lineage", "Knobs"):
        assert experiment_only not in page
    rows = page.split("<h3>pieces</h3>")[1].split("<h3>recent activity</h3>")[0]
    assert rows.index("<td>feature</td>") < rows.index("<td>untested</td>") < rows.index("<td>other</td>")
    feature = rows.split("<td>feature</td>")[1].split("</tr>")[0]
    assert "rerun mismatch" in feature and 'class="v-fail">fail</a> 0/1 checks' in feature and signature in feature
    assert "pass" not in feature
    assert "not run at this commit" in rows.split("<td>untested</td>")[1].split("</tr>")[0]
    assert f"check run of feature at {sha[:12]}: fail 0/1 checks: {signature}" in page  # the activity line
    assert "improved" not in runs and "<td>fail</td>" in runs and "<td>pass</td>" in runs
    assert "<td>fail</td>" in filtered and "<td>pass</td>" in filtered  # the outcome filter is not applied
    assert f"check run: fail 0/1 checks: {signature}" in record and "improved" not in record


def test_a_pass_in_a_dirty_checkout_is_not_shown_beside_the_reported_commit(db_url: str) -> None:
    """Review of PR #67: a test passed only in the implementer's checkout with uncommitted changes, never at the
    reported SHA, and the overview showed "pass 1/1" beside that SHA. A dirty run tested something else."""
    from benchbook.code import status as code_status
    from benchbook.packs import load_pack

    defaults = load_pack("code").project_defaults
    name = make_project(db_url, metric=defaults["metric"], direction=defaults["direction"], pack="code",
                        settings=dict(defaults["settings"]))
    impl = agent(db_url, name, "impl-1")
    dirty_only, mixed = "a" * 40, "b" * 40
    for piece, sha in (("dirty-only", dirty_only), ("mixed", mixed)):
        impl.propose_claim("completion", f"{piece} is complete at {sha[:12]}", payload={"piece": piece, "commit": sha})
    attempt(impl, "dirty-only", status="ok", sha=dirty_only, dirty=True)
    clean = attempt(impl, "mixed", status="fail", sha=mixed)
    attempt(impl, "mixed", status="ok", sha=mixed, dirty=True)  # newer, and decides nothing
    rows = {r["piece"]: r for r in code_status.pieces(impl)}
    assert rows["dirty-only"]["run"] is None and rows["dirty-only"]["verdict"] is None
    assert rows["mixed"]["run"] == clean.experiment_id and rows["mixed"]["verdict"] == "fail"
    with TestClient(create_app(name, with_mcp=False), base_url="http://127.0.0.1:7466") as client:
        page = client.get("/").text
    pieces = page.split("<h3>pieces</h3>")[1].split("<h3>recent activity</h3>")[0]
    dirty_row = pieces.split("<td>dirty-only</td>")[1].split("</tr>")[0]
    assert "not run at this commit" in dirty_row and "pass" not in dirty_row
    assert "pass" not in pieces.split("<td>mixed</td>")[1].split("</tr>")[0]


def test_host_header_is_checked(lead: Ledger) -> None:
    app = create_app(lead.project_id, with_mcp=True)
    with TestClient(app, base_url="http://localhost:7466") as client:
        assert client.get("/tasks").status_code == 200
        # DNS rebinding: a page on attacker.example resolving to 127.0.0.1 sends its own Host header
        assert client.get("/tasks", headers={"Host": "attacker.example"}).status_code == 400
        assert client.get("/events", headers={"Host": "attacker.example:7466"}).status_code == 400
    assert allowed_hosts("127.0.0.1") == ["localhost", "127.0.0.1", "[::1]"]
    assert allowed_hosts("10.0.0.5")[-1] == "10.0.0.5" and allowed_hosts("fe80::1")[-1] == "[fe80::1]"


@pytest.mark.parametrize(("host", "authority"), [
    ("0.0.0.0", "lab-box"), ("::", "[fd00::1]"), ("10.0.0.5", "10.0.0.5"),
    ("fd00::1", "[fd00::1]"), ("lab-box", "lab-box"),
])
def test_non_loopback_bind_needs_a_token(lead: Ledger, monkeypatch: pytest.MonkeyPatch,
                                        host: str, authority: str) -> None:
    monkeypatch.delenv("BENCHBOOK_SERVE_TOKEN", raising=False)
    with pytest.raises(BenchbookError, match="BENCHBOOK_SERVE_TOKEN"):
        create_app(lead.project_id, host=host)
    app = create_app(lead.project_id, host=host, token="s3cret")
    with TestClient(app, base_url=f"http://{authority}:7466") as client:
        assert client.get("/tasks").status_code == 401
        assert client.get("/tasks", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/tasks", headers={"Authorization": "Bearer s3cret"}).status_code == 200
        assert client.post("/mcp", json=MCP_INIT, headers=MCP_HEADERS).status_code == 401
        init = client.post("/mcp", json=MCP_INIT, headers={**MCP_HEADERS, "Authorization": "Bearer s3cret"})
        assert init.status_code == 200
        first = client.get("/?token=s3cret", follow_redirects=False)
        assert first.status_code == 303 and "benchbook_token" in first.headers["set-cookie"]
        assert first.headers["location"] == "/"
        assert "s3cret" not in client.get(first.headers["location"]).text
        assert client.get("/tasks").status_code == 200  # the cookie now carries it


@pytest.mark.parametrize(("host", "authority"), [("127.0.0.2", "127.0.0.2"), ("::1", "[::1]")])
def test_loopback_bind_allows_its_host_header(lead: Ledger, host: str, authority: str) -> None:
    app = create_app(lead.project_id, host=host)
    with TestClient(app, base_url=f"http://{authority}:7466") as client:
        assert client.get("/tasks").status_code == 200
        assert client.post("/mcp", json=MCP_INIT, headers=MCP_HEADERS).status_code == 200


def test_event_clients_share_one_listen_connection(lead: Ledger) -> None:
    hub = NotifyHub(lead.url, notification_channel(lead.project_id))

    async def run() -> None:
        async with hub.subscribe() as a, hub.subscribe() as b:
            await asyncio.sleep(1.0)  # let the listener connect
            await asyncio.to_thread(lead.create_tasks, [{"title": "ping"}])
            got = await asyncio.wait_for(asyncio.gather(a.get(), b.get()), timeout=10)
            assert all(got)
        assert hub._task is None and not hub.subscribers

    asyncio.run(run())
    assert hub.connects == 1


def client_for(pid: str) -> TestClient:
    return TestClient(create_app(pid, with_mcp=False), base_url="http://127.0.0.1:7466")


def test_the_overview_puts_observed_and_verified_side_by_side(db_url: str) -> None:
    ab = AB(db_url)
    with client_for(ab.pid) as client:
        page = client.get("/").text
        for needle in ("Scope <b>split=dev</b>", "Best observed", ">0.95<", "Best verified improvement", ">0.79<",
                       "independent reruns 0.785", "Compared with when decided", "epsilon 0.01",
                       "Next run compared with", "Why the best observed run is not the verified one",
                       "independent reruns 0.665", "<svg class=\"chart\"", "verified c:", "inconclusive c:",
                       "recent decisions"):
            assert needle in page, needle
        # the order a reader meets them in: scope, numbers, reason, chart, decisions
        order = [page.index(k) for k in ("Scope <b>", "Best observed", "Best verified improvement",
                                         "Why the best observed", "<svg", "recent decisions")]
        assert order == sorted(order)
        assert client.get("/mcp").status_code == 404  # with_mcp=False
        part = client.get("/?p=dev&partial=1", headers={"HX-Request": "true"})
        assert "<html" not in part.text and 'hx-sync="this:replace"' in part.text and ">0.79<" in part.text
        # the claim's page shows the runs the rerun decisions compared, for the refused claim too
        rec = client.get(f"/r/c:{str(ab.claim_a)[:8]}").text
        assert "what the rerun decision compared" in rec and "inconclusive" in rec
        assert "<b>0.76</b>" in rec and "<b>0.665</b>" in rec and "<b>0.7</b>" in rec
        assert rec.count(">original<") == 1 and rec.count(">rerun<") == 2 and "the baseline's runs" in rec
        # a new decision shows up on the next read: invalidating the baseline run takes B out
        ab.lead.decide(ab.base, "invalidated", "human", "wrong data")
        page = client.get("/").text
        assert "nothing verified by rerun yet" in page and "A higher run" not in page


def test_partitions_are_shown_apart_and_an_unknown_one_is_a_404(db_url: str) -> None:
    pid = make_project(db_url, epsilon=0.0, settings={"partition_key": "split"})
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    for s, v in ((0, 0.6), (1, 0.61)):
        w.record_experiment({"split": "dev", "m": 1}, {"score": v}, seed=s)
    w.record_experiment({"split": "holdout", "m": 1}, {"score": 0.9}, seed=0)
    w.record_experiment({"m": 2}, {"score": 0.99}, seed=0)
    with client_for(pid) as client:
        page = client.get("/").text  # the scope with the most runs
        assert "Scope <b>split=dev</b>" in page and ">0.61<" in page and ">0.9<" not in page
        assert '<option selected>dev</option>' in page and "<option >holdout</option>" in page
        assert "<option >(none)</option>" in page
        page = client.get("/?p=holdout").text
        assert "Scope <b>split=holdout</b>" in page and ">0.9<" in page and ">0.61<" not in page
        page = client.get("/?p=(none)").text
        assert "Scope <b>runs without split</b>" in page and ">0.99<" in page
        missing = client.get("/?p=Dev")
        assert missing.status_code == 404 and "no partition 'Dev'" in missing.text


def test_empty_and_unverified_states(db_url: str) -> None:
    pid = make_project(db_url)
    with client_for(pid) as client:
        page = client.get("/").text
        assert "No successful run" in page and "benchbook demo" in page and "<svg" not in page
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment({"m": 1}, {"score": 0.5}, seed=0)
    with client_for(pid) as client:
        page = client.get("/").text
        assert "nothing verified by rerun yet" in page and "no claim cites this configuration" in page
        assert "Scope <b>whole project (no partition_key)</b>" in page


def test_an_autoresearch_page_keeps_its_cards_under_the_results(db_url: str) -> None:
    from tests.test_core_ext import cfg, ml_project

    pid = ml_project(db_url)
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment(cfg("h100/x"), {"val_bpb": 1.0}, code_ref="a")
    with client_for(pid) as client:
        page = client.get("/").text
        assert "Best observed" in page and "awaiting replication" in page
        assert page.index("Best observed") < page.index("awaiting replication")
        assert client.get("/lineage?p=nope").status_code == 404


def test_unknown_or_unclassified_partitions_never_give_a_500(db_url: str) -> None:
    """Review of the work order: an unknown ?p= raised on pages that render() serves, and '(none)' reached pages that
    do not map it."""
    from tests.test_core_ext import cfg, ml_project

    pid = make_project(db_url, settings={"partition_key": "split"})
    w = Ledger.open(project=pid, agent="w1", database_url=db_url)
    w.record_experiment({"split": "dev"}, {"score": 0.5}, seed=0)
    w.record_experiment({"x": 1}, {"score": 0.4}, seed=0)
    with client_for(pid) as client:
        for path in ("/experiments", "/claims", "/tasks", "/lineage", "/knobs"):
            r = client.get(f"{path}?p=old")
            assert r.status_code == 404 and "no partition 'old'" in r.text, path
        page = client.get("/?p=(none)").text
        assert "runs without split" in page  # the nav does not carry '(none)' to pages that cannot show it
        assert 'href="/experiments?p=' not in page and 'href="/lineage?p=' not in page
    ml = ml_project(db_url)
    Ledger.open(project=ml, agent="w1", database_url=db_url).record_experiment(cfg("h100/x"), {"val_bpb": 1.0},
                                                                               code_ref="a")
    with client_for(ml) as client:
        assert client.get("/?p=(none)").status_code == 404


def test_a_claim_page_survives_a_rerun_check_with_short_ids(db_url: str) -> None:
    ab = AB(db_url)
    w = ab.lead.as_agent("w7")
    run = w.record_experiment({"split": "dev", "method": "Z"}, {"score": 0.5}, seed=0).id
    c = w.propose_claim("observation", "Z is fine", evidence=[(run, "supports")]).id
    ab.lead.decide(c, "inconclusive", "rerun", "by hand", [run],  # type: ignore[list-item]
                   oracle_detail={"rerun_check": {"baseline_runs": ["e:1a2b3c4d", 7, str(ab.base)], "mean": 0.5}})
    with client_for(ab.pid) as client:
        r = client.get(f"/r/c:{str(c)[:8]}")
        assert r.status_code == 200 and "the baseline's runs" in r.text
