"""`benchbook demo`: the verification cycle on a scripted CPU simulation, in a temporary ledger that is removed at exit.

Four scripted workers record a baseline and two candidates through the SDK, one repeat is refused as a duplicate,
other workers rerun both candidates with new seeds, and the lead asks for `verified` by oracle rerun against the
baseline run. A's single 0.95 does not reproduce (independent mean 0.665, needs more than 0.71) and is decided
inconclusive with the refusal as rationale; B (0.80, 0.77, 0.80) is verified. Every verdict printed is what the ledger
returned, and the demo exits 1 when one differs from the script (docs/demo.md)."""
from __future__ import annotations

import json
import os
import shutil
import signal
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SIM_LINE = "Simulation · scripted workers · no model calls"
PROJECT = "demo"
METRIC = "score"
EPSILON = 0.01
SPLIT = "dev"
# A scripted evaluator: each method has a true score and each seed adds a fixed noise term, so every run gives the
# same value on every machine. A's seed 0 is the lucky one.
TRUE_SCORE = {"base": 0.70, "A": 0.66, "B": 0.79}
NOISE = {("base", 0): 0.0, ("A", 0): 0.29, ("A", 1): -0.01, ("A", 2): 0.02,
         ("B", 0): 0.01, ("B", 1): -0.02, ("B", 2): 0.01}
WORKERS = ("worker-1", "worker-2", "worker-3", "worker-4")
SCRUBBED_PREFIXES = ("BENCHBOOK_", "ASSAY_", "PG")
DOCS = "https://github.com/Jake-Network/benchbook/blob/main/docs/demo.md"


class DemoFailure(Exception):
    """A verdict the script expects did not come back: a bug, not a failed experiment."""


def evaluate(method: str, seed: int) -> float:
    return round(TRUE_SCORE[method] + NOISE[(method, seed)], 6)


SOCKET_BUDGET = 103  # bytes in a Unix socket path on macOS (104 with the final NUL); Linux allows 107


def _short_temp() -> str:
    """The temporary folder, or /tmp when it is too long for the server's socket, which lives in the data folder:
    <tmp>/benchbook-demo-XXXXXXXX/pg/.s.PGSQL.5432 has to fit in SOCKET_BUDGET (a long TMPDIR made the embedded
    server fail to start on macOS)."""
    base = tempfile.gettempdir()
    size = len(os.fsencode(base)) + len("/benchbook-demo-12345678/pg/.s.PGSQL.5432")
    if size <= SOCKET_BUDGET or not os.path.isdir("/tmp"):
        return base
    return "/tmp"


def _socket_dir(pgdata: Path) -> Path | None:
    """The socket directory of the server running in pgdata (line 5 of postmaster.pid), or None."""
    try:
        lines = (pgdata / "postmaster.pid").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return Path(lines[4]) if len(lines) > 4 and lines[4].startswith("/") else None


def _interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


@contextmanager
def isolated() -> Iterator[Path]:
    """A temporary directory holding the demo's own embedded Postgres, with every BENCHBOOK_*, ASSAY_* and PG*
    variable of the caller removed until the end, so neither the user's project and database nor a libpq setting is
    read or changed. On the way out (success, error, Ctrl+C or SIGTERM) the server started here is stopped and the
    directory removed; the caller's environment and working directory come back. SIGHUP counts as Ctrl+C."""
    from .checks.rerun import _signals_held
    from .core.ledger import Ledger
    from .db.conn import database_url, is_cluster, stop_embedded
    from .errors import BenchbookError

    saved_env, saved_cwd = dict(os.environ), os.getcwd()
    caught = [s for s in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)) if s is not None]
    previous = {s: signal.signal(s, _interrupt) for s in caught}
    tmp = None
    try:
        # initdb runs a single-user backend before pg_ctl can stop the server. Let startup finish and
        # reap its subprocesses before handling a pending Ctrl+C, including a signal to the whole group.
        with _signals_held():
            tmp = Path(tempfile.mkdtemp(prefix="benchbook-demo-", dir=_short_temp()))
            for k in [k for k in os.environ if k.startswith(SCRUBBED_PREFIXES)]:
                del os.environ[k]
            os.environ["BENCHBOOK_DATA_DIR"] = str(tmp / "pg")
            os.chdir(tmp)
            os.environ["BENCHBOOK_DATABASE_URL"] = database_url()
        yield tmp
    finally:
        try:
            with _signals_held():
                os.chdir(saved_cwd)
                if tmp is not None:
                    pgdata = tmp / "pg"
                    try:
                        Ledger.close_all()
                    finally:
                        sockets = _socket_dir(pgdata)
                        if is_cluster(pgdata) and not stop_embedded(pgdata):
                            raise BenchbookError(f"could not confirm shutdown of {pgdata}")
                        if (pgdata / "postmaster.pid").exists():
                            raise BenchbookError(f"unexpected PostgreSQL PID file; keeping {pgdata}")
                        if sockets is not None and sockets.is_dir() and not any(sockets.iterdir()):
                            sockets.rmdir()
                        shutil.rmtree(tmp)
        finally:
            os.environ.clear()
            os.environ.update(saved_env)
            for s, handler in previous.items():
                signal.signal(s, handler)


def scenario(say: Callable[[str], None]) -> tuple[list[dict[str, Any]], Any]:
    """Run the script against the ledger of the current environment; returns the steps and the results summary."""
    from .core import results
    from .core.ids import short
    from .core.ledger import Ledger
    from .errors import InvalidTransition

    Ledger.init_project(PROJECT, goal=f"{SIM_LINE}. Find a configuration that beats the baseline on the dev split.",
                        metric=METRIC,
                        direction="max", epsilon=EPSILON, settings={"partition_key": "split"})
    lead = Ledger.open(project=PROJECT, agent="lead")
    w = {name: lead.as_agent(name) for name in WORKERS}
    steps: list[dict[str, Any]] = []

    def expect(ok: bool, what: str) -> None:
        if not ok:
            raise DemoFailure(what)

    def run(worker: str, method: str, seed: int) -> Any:
        value = evaluate(method, seed)
        r = w[worker].record_experiment({"split": SPLIT, "method": method}, {METRIC: value}, seed=seed,
                                        code_ref=f"sim-{method}")
        if r.id is None:
            raise DemoFailure(f"{worker}'s {method} seed {seed} was not stored")
        steps.append({"step": "run", "agent": worker, "method": method, "seed": seed, "value": value,
                      "id": short("experiment", r.id), "outcome": r.outcome})
        return r

    say("1. Baseline and two candidates, one run each")
    base = run("worker-1", "base", 0)
    a0 = run("worker-2", "A", 0)
    b0 = run("worker-3", "B", 0)
    for r, who, m in ((base, "worker-1", "base"), (a0, "worker-2", "A"), (b0, "worker-3", "B")):
        say(f"   {who}  {m:<4} seed 0  {r.primary_value:.2f}  recorded {r.outcome}"
            + ("  (compared with the best single run so far, A's 0.95)" if m == "B" else ""))
    expect((base.outcome, a0.outcome, b0.outcome) == ("improved", "improved", "worse"),
           f"first-run outcomes were {base.outcome}, {a0.outcome}, {b0.outcome}")

    say("2. Claims")
    ca = w["worker-2"].propose_claim("observation", "Method A beats the baseline on dev",
                                     evidence=[(a0.id, "supports")]).id
    cb = w["worker-3"].propose_claim("observation", "Method B beats the baseline on dev",
                                     evidence=[(b0.id, "supports")]).id
    for c, r in ((ca, a0), (cb, b0)):
        lead.decide(c, "supported", "metric", "its first run beat the baseline", [r.id])
    steps.append({"step": "claims", "A": short("claim", ca), "B": short("claim", cb), "status": "supported"})
    say(f"   worker-2 claims A beats the baseline ({short('claim', ca)}), worker-3 claims B does "
        f"({short('claim', cb)}); the lead marks both supported")

    say("3. A repeat of a recorded run is refused before it counts")
    dup = w["worker-4"].record_experiment({"split": SPLIT, "method": "A"}, {METRIC: evaluate("A", 0)}, seed=0,
                                          code_ref="sim-A")
    expect(dup.id is None and dup.duplicate_of == a0.id, "the repeat of A seed 0 was not refused")
    steps.append({"step": "duplicate", "agent": "worker-4", "method": "A", "seed": 0,
                  "refused": True, "duplicate_of": short("experiment", a0.id)})
    say(f"   worker-4 records A seed 0 again: refused, duplicate of {short('experiment', a0.id)}")

    say("4. Other workers rerun both candidates with new seeds")
    a1 = run("worker-3", "A", 1)
    expect(a1.duplicate_of is None, "a new seed was stored as a repeat")
    a2 = run("worker-4", "A", 2)
    b1 = run("worker-4", "B", 1)
    b2 = run("worker-1", "B", 2)
    say(f"   A: worker-3 seed 1 {a1.primary_value:.2f}, worker-4 seed 2 {a2.primary_value:.2f}   "
        f"B: worker-4 seed 1 {b1.primary_value:.2f}, worker-1 seed 2 {b2.primary_value:.2f}")

    say(f"5. The lead asks for verified by rerun against the baseline run {short('experiment', base.id)}")
    try:
        lead.decide(ca, "verified", "rerun", "three seeds by three workers", [a0.id, a1.id, a2.id],
                    baseline_ids=[base.id])
    except InvalidTransition as e:
        refusal, refused = str(e), e.check
    else:
        raise DemoFailure("A's lucky run was verified")
    expect(refused is not None, "the refusal carried no numbers")
    da = lead.decide(ca, "inconclusive", "rerun", refusal[:1000], [a0.id, a1.id, a2.id],
                     oracle_detail={"rerun_check": refused})
    steps.append({"step": "verify", "claim": short("claim", ca), "verified": False, "refusal": refusal,
                  "decision": short("decision", da.id), "status": "inconclusive"})
    say(f"   A refused: {refusal.split('. ')[0]}.")
    say(f"     the lead records A inconclusive ({short('decision', da.id)}), not refuted")
    db = lead.decide(cb, "verified", "rerun", "three seeds by three workers", [b0.id, b1.id, b2.id],
                     baseline_ids=[base.id])

    res = results.summarize(lead)
    (s,) = res.scopes
    v = s.best_verified
    expect(v is not None and v.decision == short("decision", db.id), "B's verified decision is not in the summary")
    assert v is not None
    steps.append({"step": "verify", "claim": short("claim", cb), "verified": True,
                  "decision": short("decision", db.id), "mean": v.mean, "rerun_mean": v.rerun_mean,
                  "baseline": v.baseline, "epsilon": v.epsilon, "status": "verified"})
    say(f"   B verified ({short('decision', db.id)}): mean {v.mean:.6g}, independent reruns "
        f"{v.rerun_mean:.6g}, both above {v.baseline:.6g} + {v.epsilon:g}")
    expect(s.best_observed is not None and s.best_observed.id == short("experiment", a0.id),
           "best observed is not A's lucky run")
    expect(s.best_verified is not None and s.best_verified.claim == short("claim", cb),
           "best verified improvement is not B")
    expect(s.observed_status is not None and s.observed_status.state == "inconclusive",
           "the summary does not say why A is not verified")
    return steps, res


def _lead() -> Any:
    from .core.ledger import Ledger

    return Ledger.open(project=PROJECT, agent="lead")


def why_lines(res: Any) -> list[str]:
    """The difference between the two numbers, from the summary's own fields."""
    (s,) = res.scopes
    b, v, st = s.best_observed, s.best_verified, s.observed_status
    if b is None or v is None or st is None:
        return []
    j = next((j for j in s.judgements if j.claim == st.claim), None)
    if j is None or j.mean is None or j.rerun_mean is None or j.baseline is None or j.epsilon is None:
        return []
    return [f"The best observed {b.value:.6g} is one run ({b.id}, {b.author}). Other workers reran that configuration: "
            f"the mean of all its runs is {j.mean:.6g}, but its independent reruns average {j.rerun_mean:.6g}, not "
            f"above {j.baseline:.6g} + {j.epsilon:g}. Verified was refused; the lead recorded {j.status} "
            f"({j.decision}), which is not refuted.",
            f"The best verified {v.mean:.6g} is the mean of {v.n} runs of another configuration; its "
            f"independent reruns alone average {v.rerun_mean:.6g}, above {v.baseline:.6g} + {v.epsilon:g}.",
            f"The next run is still compared with {s.next_baseline.value:.6g}: "
            f"{s.next_baseline.source}. A verified result is what to build on; the ledger does not adopt it by itself."]


def serve(port: int) -> None:
    """The viewer on the demo's ledger, on 127.0.0.1 only and without the MCP endpoint, until Ctrl+C. port 0, or a
    port in use, takes a free one; the URL printed is the one bound."""
    import logging
    import socket

    import uvicorn

    from .web.app import create_app

    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)
    app = create_app(PROJECT, with_mcp=False, host="127.0.0.1")
    # A signal to a running viewer asks the server to stop. Raising KeyboardInterrupt while
    # Uvicorn is initializing logging or closing a connection can interrupt its cleanup.
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, log_level="warning", timeout_graceful_shutdown=1))

    def request_shutdown(signum: int, frame: Any) -> None:
        server.should_exit = True

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        signals.append(signal.SIGHUP)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        previous = {sig: signal.signal(sig, request_shutdown) for sig in signals}
        try:
            print(f"\nViewer: {url}\n(Ctrl+C stops it and removes the temporary ledger)", flush=True)
            server.run(sockets=[sock])
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def run(json_out: bool = False, serve_port: int | None = None, report_path: Path | None = None) -> int:
    from . import report as reports
    from ._version import __version__
    from .errors import BenchbookError

    t0 = time.perf_counter()

    def say(text: str) -> None:
        if not json_out:
            print(text, flush=True)

    target, kind = None, None
    if report_path is not None:  # checked, and made absolute, before the demo moves to its temporary directory
        try:
            kind = reports.format_for(report_path)
            target = reports.check_target(report_path, force=False)
        except BenchbookError as e:
            raise BenchbookError(f"--report: {e}") from e
    if not json_out:
        print(SIM_LINE, flush=True)
        print(f"benchbook {__version__} · a temporary ledger in a new directory, removed at exit\n", flush=True)
    served = False
    try:
        with isolated():
            steps, res = scenario(say)
            if target is not None and kind is not None:
                from .core import results

                full = results.summarize(_lead(), chart=kind == "html")
                reports.write(target, reports.render(full, full.scopes[0], kind, simulation=True), force=False)
                say(f"wrote {target}")
            if serve_port is not None:
                report(res, time.perf_counter() - t0)
                served = True
                serve(serve_port)
    except KeyboardInterrupt:
        if served:
            return 0

        message = "demo interrupted"
        if json_out:
            print(json.dumps({"ok": False, "error": message}))
        else:
            print(message, file=sys.stderr)
        return 130
    except DemoFailure as e:
        raise BenchbookError(f"the demo did not go as scripted: {e}") from e
    except OSError as e:
        raise BenchbookError(f"demo failed: {e}") from e
    if served:
        return 0
    elapsed = time.perf_counter() - t0
    if json_out:
        print(json.dumps({"simulation": True, "note": SIM_LINE, "version": __version__, "steps": steps,
                          "results": res.model_dump(mode="json"), "elapsed_s": round(elapsed, 2),
                          "report": str(target) if target else None}, ensure_ascii=False))
        return 0
    report(res, elapsed)
    print("  benchbook demo --serve             the same cycle, then its ledger in the viewer")
    print("  benchbook demo --report demo.html  the same cycle, written to a file you can share")
    print(f"  your own project: {DOCS}")
    return 0


def report(res: Any, elapsed: float) -> None:
    from .core import results

    print("\nResults")
    print("\n".join(results.text(res)))
    print("\nWhy the two differ")
    for line in why_lines(res):
        print(f"  {line}")
    print(f"\nDone in {elapsed:.1f} s. Next:")
