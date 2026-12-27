"""All business logic lives here (P10). CLI, MCP server, web viewer and hooks are thin adapters."""
from __future__ import annotations

import atexit
import json
import math
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from statistics import fmean
from typing import Any, TypeGuard
from uuid import UUID

import psycopg
from jsonschema import Draft202012Validator
from psycopg import sql as psql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .. import config as localcfg
from ..db import conn as dbconn
from ..db.migrate import head as migrate_head
from ..db.migrate import migrate as run_migrate
from ..errors import (
    Ambiguous,
    BenchbookError,
    Conflict,
    InvalidTransition,
    LeaseLost,
    NotFound,
    PermissionDenied,
    ValidationFailed,
)
from ..packs import Pack, check, depth, load_pack
from . import globs, identity
from .blobs import BLOB_PREFIX, blob_digest
from .dedup import canonical_json, dedup_key, statement_hash
from .ids import KIND_BY_PREFIX, TABLE, short
from .models import ClaimResult, Decision, ExperimentRecord, ExperimentSummary, Project, RecordResult, Task, TriedResult
from .tokens import estimate_tokens

ROLES = ("worker", "orchestrator", "human", "harness")
DECIDERS = ("orchestrator", "human")
RUN_STATUSES = ("ok", "error", "timeout", "invalid")
RELATIONS = ("supports", "refutes", "derived_from", "depends_on", "supersedes", "replicates", "cites")
ORACLES = ("metric", "rerun", "pytest", "lean", "human", "llm_judge", "none", "environment")
NON_LLM_ORACLES = ("metric", "rerun", "pytest", "lean", "human")
CARD_TAG = "plan-card"  # a piece of the lead's plan (code/plan.py), which alone makes, changes and cancels them
# The one test for a card, for a query with the tasks as t. A task may have the tag from before it was reserved.
IS_CARD = f"('{CARD_TAG}' = ANY(t.tags) AND t.max_attempts = 0 AND jsonb_typeof(t.spec -> 'piece') = 'string')"
UNREPORTED = "unreported"  # the reporter of a commit a lead verified though no one had given it as done
_CARD_ONLY = f"{CARD_TAG} marks the pieces of the lead's plan (benchbook plan add)"
CLAIM_STATUSES = ("supported", "refuted", "inconclusive", "verified", "superseded", "retracted")
# §6.1: transitions the SDK accepts without force=True
TRANSITIONS: dict[str, set[str]] = {
    "proposed": {"supported", "refuted", "inconclusive", "superseded", "retracted"},
    "inconclusive": {"supported", "refuted", "superseded", "retracted"},
    "supported": {"verified", "refuted", "inconclusive", "superseded", "retracted"},
    "verified": {"superseded", "retracted"},
    "refuted": set(),
    "superseded": set(),
    "retracted": set(),
}
# A claim a later one replaces (supersede_open): one nobody has judged yet. supported, verified, refuted and retracted
# record a judgement, which a replacement must not overwrite.
SUPERSEDABLE = ("proposed", "inconclusive")
# A claim that can replace another: not a judged-wrong (refuted), withdrawn (retracted) or itself replaced one. A
# pending or inconclusive report still replaces the earlier one: the implementer reported the piece again whatever its
# re-run says, and runs that disagree judge neither report.
SUPERSEDERS = ("proposed", "inconclusive", "supported", "verified")
# The first key of a claim's judgement lock (Ledger.judging), a keyspace apart from the one-key project lock.
_JUDGING_LOCK = 0x6262
SQL_ROW_LIMIT = 200
SQL_TOKEN_LIMIT = 4000
_FORBIDDEN_SQL = re.compile(
    r"\b(set_config|set\s+role|reset|set\s+session|pg_read_\w+|pg_ls_dir|lo_\w+|dblink\w*|copy|"
    r"pg_terminate_backend|pg_cancel_backend|pg_settings|query_to_xml\w*|cursor_to_xml\w*|table_to_xml\w*|"
    r"schema_to_xml\w*|database_to_xml\w*|pg_file\w*|pg_stat_file)\b"
    # U&"..." / U&'...' spell any identifier or string with escapes (U&"set\005fconfig" is set_config)
    r"|\bu&\s*[\"']",
    re.IGNORECASE,
)
_ARTIFACTS = Draft202012Validator({
    "type": "array",
    "items": {"type": "object", "required": ["uri"],
              "properties": {"uri": {"type": "string", "minLength": 1}, "kind": {"type": "string"},
                             "sha256": {"type": "string"}, "bytes": {"type": "integer"}}},
})
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SHORT_RE = re.compile(r"^(?:([ectsdl]):)?([0-9a-f-]{4,36})$")


# The settings benchbook reads (docs/schema.md, projects.settings). update_settings stores any key; the CLI warns about
# others, since a typo such as lease_second is otherwise kept silently and read by nothing.
KNOWN_SETTINGS = ("config_schema", "lease_seconds", "max_lease_seconds", "worker_intents", "partition_key",
                  "partitions", "rerun_min_seeds", "rerun_min_authors", "blob_max_bytes", "outcome_baseline",
                  "epsilon_floor", "replicates", "knob_ignore", "ar_partition_aliases", "last_knobs", "last_code_hash",
                  "last_code_hashes")

_LEASE_MAX = 365 * 24 * 3600  # a year: a lease of 1e14 s passed and every claim then failed on interval overflow


def _whole(least: int, most: int | None = None) -> Callable[[Any], str | None]:
    def ok(v: Any) -> str | None:
        good = isinstance(v, int) and not isinstance(v, bool) and v >= least and (most is None or v <= most)
        return None if good else f"must be a whole number >= {least}" + (f" and <= {most}" if most else "")
    return ok


def _of(kind: type, what: str) -> Callable[[Any], str | None]:
    return lambda v: None if isinstance(v, kind) and not (kind is int and isinstance(v, bool)) else f"must be {what}"


# What each known setting must hold, checked before a change is stored (settings_problems): a wrong type was saved and
# broke later writes (partition_key ["split"] made every scored record fail), and lease_seconds 0 was saved and read
# as the 900 s default. config_schema is checked as a JSON Schema on its own; last_* are autoresearch's state.
_SETTING_RULES: dict[str, Callable[[Any], str | None]] = {
    "lease_seconds": _whole(1, _LEASE_MAX), "max_lease_seconds": _whole(1, _LEASE_MAX), "rerun_min_seeds": _whole(1),
    "rerun_min_authors": _whole(1), "blob_max_bytes": _whole(1), "replicates": _whole(0),
    "partition_key": lambda v: None if isinstance(v, str) and v.strip() else "must be a non-empty string",
    "worker_intents": _of(bool, "true or false"),
    "outcome_baseline": lambda v: None if v in ("verified", "best") else 'must be "verified" or "best"',
    "partitions": _of(dict, "an object"), "ar_partition_aliases": _of(dict, "an object"),
    "epsilon_floor": lambda v: None if _num(v) is not None and v >= 0 else "must be a number >= 0",
    "knob_ignore": lambda v: (None if isinstance(v, list) and all(isinstance(x, str) for x in v)
                              else "must be a list of strings"),
}


def settings_problems(patch: dict[str, Any]) -> list[str]:
    """Known settings in a patch whose value benchbook cannot use; null (removal) and unknown keys pass."""
    return [f"{k}: {why} (got {json.dumps(v)})" for k, v in patch.items()
            if v is not None and (rule := _SETTING_RULES.get(k)) and (why := rule(v))]

# No 'expired' event since the task's last 'claimed' one (task id: %(t)s), so a lease expires once
# (Ledger._mark_expired).
_NO_EXPIRY_SINCE_CLAIM = """NOT EXISTS (
    SELECT 1 FROM benchbook.task_events x WHERE x.task_id = %(t)s AND x.event = 'expired'
      AND x.id > coalesce((SELECT max(c.id) FROM benchbook.task_events c
                           WHERE c.task_id = %(t)s AND c.event = 'claimed'), 0))"""


def jsonable(v: Any) -> Any:
    if isinstance(v, (bytes, memoryview)):
        import base64

        return base64.b64encode(bytes(v)).decode("ascii")
    if isinstance(v, (UUID, Decimal)):
        return str(v) if isinstance(v, UUID) else float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None




class Ledger:
    """A handle on one project's ledger, acting as one agent."""

    _pools: dict[str, ConnectionPool[Any]] = {}
    _pools_lock = threading.Lock()
    _migrated: set[str] = set()

    def __init__(self, url: str, project: Project, agent: str, role: str, token: str | None = None):
        self.url = url
        self.project = project
        self.project_id = project.id
        self.agent = agent
        self.role = role
        self.token = token  # set: every transaction of this handle is bound to `agent` by its token (identity.py)
        self.pack: Pack = load_pack(project.pack)
        cs = project.settings.get("config_schema")
        # (schema, its validator): _config_validator re-reads the schema, since another process may change it
        self._schema: tuple[Any, Draft202012Validator | None] = (cs, Draft202012Validator(cs) if cs is not None
                                                                   else None)

    # ------------------------------------------------------------------ setup

    @classmethod
    def _pool(cls, url: str) -> ConnectionPool[Any]:
        with cls._pools_lock:
            pool = cls._pools.get(url)
            if pool is None:
                pool = ConnectionPool(url, min_size=1, max_size=8, open=True, num_workers=1,
                                      kwargs={"row_factory": dict_row, "autocommit": False})
                if not cls._pools:
                    atexit.register(cls.close_all)
                cls._pools[url] = pool
            return pool

    @classmethod
    def close_all(cls) -> None:
        with cls._pools_lock:
            for pool in cls._pools.values():
                pool.close(timeout=0.5)
            cls._pools.clear()

    @classmethod
    def ensure_schema(cls, database_url: str | None = None) -> str:
        url = dbconn.database_url(database_url)
        if url not in cls._migrated:
            run_migrate(url)
            cls._migrated.add(url)
        return url

    @classmethod
    def open(cls, project: str | None = None, agent: str | None = None, role: str | None = None,
             database_url: str | None = None, token: str | None = None) -> Ledger:
        """Open a project's ledger. Project comes from the argument, BENCHBOOK_PROJECT or .benchbook/config.toml.
        Agent comes from the argument or BENCHBOOK_AGENT; there is no default, so a process that forgot to name
        itself cannot act as 'human' by accident. An unknown agent is registered with `role`
        (default worker; 'human' defaults to the human role).

        With a token (the argument or BENCHBOOK_TOKEN, issued by `benchbook agent add`) the agent is the one the
        token belongs to: no name is needed, a different name is refused, and nothing is registered."""
        project = project or localcfg.load().project
        if not project:
            raise BenchbookError("no project: pass project=, set BENCHBOOK_PROJECT, or run `benchbook init`")
        agent = agent or localcfg.env("AGENT")
        token = token or localcfg.env("TOKEN")
        if not agent and not token:
            raise BenchbookError("no agent name: set BENCHBOOK_AGENT=<name> or pass --agent <name> "
                             "(a person deciding by hand uses `benchbook decide ... --as human`)")
        url = cls.ensure_schema(database_url)
        with cls._pool(url).connection() as conn:
            row = conn.execute("SELECT * FROM benchbook.projects WHERE id = %s", (project,)).fetchone()
            if row is None:
                raise NotFound(f"project {project!r} does not exist; run `benchbook init --project {project}`")
            p = Project(**row)
            if token:
                owner, actual = identity.authenticate(conn, p.id, token)
                if agent and agent != owner:
                    raise PermissionDenied(f"the token belongs to agent {owner}; it cannot act as {agent}. "
                                           f"Use --agent {owner} (or drop the name), or that agent's own token.")
                agent = owner
            else:
                assert agent is not None
                try:
                    actual = cls._ensure_agent(conn, p.id, agent, role)
                except psycopg.errors.InsufficientPrivilege as e:
                    raise PermissionDenied(
                        "this database login cannot register agents (it is not the owner's): set BENCHBOOK_TOKEN "
                        "to the token an operator issued for you with `benchbook agent add`") from e
        return cls(url, p, agent, actual, token)

    @staticmethod
    def _ensure_agent(conn: psycopg.Connection[Any], project_id: str, agent: str, role: str | None,
                      model: str | None = None) -> str:
        if not agent or len(agent) > 100:
            raise BenchbookError("agent name must be 1-100 characters")
        want = role or ("human" if agent == "human" else "worker")
        if want not in ROLES:
            raise BenchbookError(f"role must be one of {ROLES}")
        conn.execute(
            "INSERT INTO benchbook.agents(project_id, id, role, model) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (project_id, agent, want, model),
        )
        r = conn.execute("SELECT role FROM benchbook.agents WHERE project_id=%s AND id=%s",
                         (project_id, agent)).fetchone()
        assert r is not None
        return str(r["role"])

    @classmethod
    def init_project(cls, id: str, title: str | None = None, goal: str = "", metric: str | None = None,
                     direction: str | None = None, epsilon: float = 0.0,
                     config_schema: dict[str, Any] | None = None, settings: dict[str, Any] | None = None,
                     database_url: str | None = None, pack: str = "core") -> tuple[Project, bool]:
        """Create a project (idempotent). Registers lead (orchestrator), human (human), hook (harness).
        Returns (project, created)."""
        if (metric is None) != (direction is None):
            raise BenchbookError("--metric and --direction go together")
        if direction not in (None, "max", "min"):
            raise BenchbookError("direction must be max or min")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", id):
            raise BenchbookError("project id must be a lowercase slug: [a-z0-9][a-z0-9_-]*")
        load_pack(pack)  # unknown packs fail before anything is written
        st = dict(settings or {})
        if problems := settings_problems(st):
            raise ValidationFailed(problems)
        if config_schema is not None:
            try:
                Draft202012Validator.check_schema(config_schema)
            except Exception as e:  # jsonschema.SchemaError
                raise ValidationFailed([f"config_schema: {e}"]) from e
            st["config_schema"] = config_schema
        url = cls.ensure_schema(database_url)
        with cls._pool(url).connection() as conn:
            row = conn.execute(
                "INSERT INTO benchbook.projects(id,title,goal,primary_metric,metric_direction,improve_epsilon,pack,"
                "settings) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING RETURNING *",
                (id, title or id, goal or "(no goal set)", metric, direction, epsilon, pack, Jsonb(st)),
            ).fetchone()
            created = row is not None
            if row is None:
                row = conn.execute("SELECT * FROM benchbook.projects WHERE id=%s", (id,)).fetchone()
            for a, r in (("lead", "orchestrator"), ("human", "human"), ("hook", "harness")):
                cls._ensure_agent(conn, id, a, r)
        return Project(**row), created

    def refresh(self) -> Project:
        """Re-read the project row (settings change while agents run)."""
        with self._conn() as conn:
            self.project = Project(**conn.execute("SELECT * FROM benchbook.projects WHERE id=%s",
                                                  (self.project_id,)).fetchone())
        return self.project

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Apply a JSON merge patch (RFC 7386) to the project settings (orchestrator/human only).
        Every change is kept as an append-only settings_events row."""
        self._require_decider()
        if not isinstance(patch, dict) or not patch:
            raise ValidationFailed(["patch: must be a non-empty JSON object"])
        canonical_json(patch)
        if problems := settings_problems(patch):
            raise ValidationFailed(problems)  # nothing stored, no settings_events row
        with self._conn() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.project_id,))
            row = conn.execute("SELECT settings FROM benchbook.projects WHERE id=%s FOR UPDATE",
                               (self.project_id,)).fetchone()
            new: dict[str, Any] = merge_patch(row["settings"], patch)
            if "config_schema" in new:
                try:
                    Draft202012Validator.check_schema(new["config_schema"])
                except Exception as e:  # jsonschema.SchemaError
                    raise ValidationFailed([f"config_schema: {e}"]) from e
            conn.execute("UPDATE benchbook.projects SET settings=%s WHERE id=%s", (Jsonb(new), self.project_id))
            conn.execute("INSERT INTO benchbook.settings_events(project_id, agent_id, patch, settings)"
                         " VALUES (%s,%s,%s,%s)", (self.project_id, self.agent, Jsonb(patch), Jsonb(new)))
        self.refresh()
        return new

    def settings_notes(self, patch: dict[str, Any]) -> list[str]:
        """What someone changing settings should know before the patch is applied: keys benchbook does not read,
        and a partition_key change in a project that already has experiments (the views re-split at once, the
        outcomes recorded so far do not)."""
        notes: list[str] = []
        if unknown := sorted(k for k in patch if k not in KNOWN_SETTINGS):
            notes.append(f"{', '.join(unknown)}: not a setting benchbook reads (a typo?); saved anyway. Known: "
                         + ", ".join(KNOWN_SETTINGS))
        if "partition_key" in patch:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT p.settings->>'partition_key' AS pk, (SELECT count(*) FROM benchbook.experiments e"
                    " WHERE e.project_id = p.id) AS n FROM benchbook.projects p WHERE p.id=%s",
                    (self.project_id,)).fetchone()
            new = patch["partition_key"]
            if row is not None and row["n"] and new != row["pk"]:
                notes.append(f"partition_key {row['pk'] or '(none)'} -> {new or '(none)'}: the best value, the "
                             "leaderboard, duplicate checks and rerun baselines split by it from now on, but the "
                             f"outcomes (improved, no_change, worse) of the {row['n']} experiments already recorded "
                             "stay as they were computed")
        return notes

    # ------------------------------------------------------------------ blobs (C2)

    def put_blob(self, data: bytes, media_type: str = "application/octet-stream") -> str:
        """Store bytes content-addressed; returns benchbook://blob/<sha256>. Re-putting returns the same URI."""
        import hashlib

        if not isinstance(data, (bytes, bytearray)):
            raise ValidationFailed(["data: must be bytes"])
        limit = int(self.project.settings.get("blob_max_bytes", 1_000_000))
        if len(data) > limit:
            raise ValidationFailed([f"blob: {len(data)} bytes, limit {limit} (settings.blob_max_bytes)"])
        digest = hashlib.sha256(data).hexdigest()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO benchbook.blobs(project_id, sha256, bytes, size, media_type, author)"
                " VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (project_id, sha256) DO NOTHING",
                (self.project_id, digest, bytes(data), len(data), media_type, self.agent))
        return BLOB_PREFIX + digest

    def get_blob(self, uri: str) -> bytes:
        """The bytes behind a blob URI (benchbook://blob/..., the pre-rename assay://blob/... or the bare sha256)."""
        digest = blob_digest(uri)
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise NotFound(f"not a blob uri: {uri!r} (expected {BLOB_PREFIX}<sha256>)")
        with self._conn() as conn:
            r = conn.execute("SELECT bytes FROM benchbook.blobs WHERE project_id=%s AND sha256=%s",
                             (self.project_id, digest)).fetchone()
        if r is None:
            raise NotFound(f"no blob {digest[:12]}… in project {self.project_id}")
        return bytes(r["bytes"])

    def as_agent(self, agent: str, role: str | None = None) -> Ledger:
        if self.token is not None:
            # A token is one agent: a handle bound by it cannot hand out another identity.
            if agent != self.agent:
                raise PermissionDenied(f"this ledger is bound to agent {self.agent} by its token; it cannot act "
                                       f"as {agent}")
            return self
        with self._conn() as conn:
            actual = self._ensure_agent(conn, self.project_id, agent, role)
        return Ledger(self.url, self.project, agent, actual)

    def _conn(self) -> Any:
        if self.token is None:
            return self._pool(self.url).connection()
        return identity.session(self._pool(self.url), self.project_id, self.token)

    def _require_decider(self) -> None:
        if self.role not in DECIDERS:
            raise PermissionDenied(
                f"agent '{self.agent}' has role {self.role}; only orchestrator or human may do this (P2)")

    # ------------------------------------------------------------------ ids

    def resolve(self, ref: str | UUID, kinds: Sequence[str] | None = None) -> tuple[str, UUID]:
        """Resolve 'e:91c0a2f1', a bare prefix or a full uuid to (kind, uuid)."""
        if isinstance(ref, UUID):
            ref = str(ref)
        s = ref.strip().lower()
        m = _SHORT_RE.match(s)
        if not m:
            raise NotFound(f"not a benchbook id: {ref!r} (expected e:/c:/t:/s:/d:/l: + hex, or a uuid)")
        pfx, body = m.groups()
        search = [KIND_BY_PREFIX[pfx]] if pfx else list(kinds or TABLE.keys())
        if kinds is not None:
            search = [k for k in search if k in kinds]
            if not search:
                raise NotFound(f"{ref!r} is not one of: {', '.join(kinds)}")
        hits: list[tuple[str, UUID]] = []
        with self._conn() as conn:
            for kind in search:
                q = psql.SQL("SELECT id FROM benchbook.{} WHERE project_id = %s AND ").format(
                    psql.Identifier(TABLE[kind]))
                if _UUID_RE.match(body):
                    rows = conn.execute(q + psql.SQL("id = %s"), (self.project_id, body)).fetchall()
                else:
                    rows = conn.execute(q + psql.SQL("id::text LIKE %s LIMIT 5"),
                                        (self.project_id, body + "%")).fetchall()
                hits += [(kind, r["id"]) for r in rows]
        if not hits:
            raise NotFound(f"no record {ref!r} in project {self.project_id}")
        if len(hits) > 1:
            raise Ambiguous(f"{ref!r} is ambiguous: " + ", ".join(short(k, i) for k, i in hits[:5]))
        return hits[0]

    def _rid(self, ref: str | UUID | None, kind: str) -> UUID | None:
        return None if ref is None else self.resolve(ref, [kind])[1]

    # ------------------------------------------------------------------ tasks

    def _lock_intents(self, conn: psycopg.Connection[Any]) -> None:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("intent:" + self.project_id,))

    @contextmanager
    def _intent_transaction(self) -> Iterator[psycopg.Connection[Any]]:
        with self._conn() as conn:
            self._lock_intents(conn)
            yield conn

    def create_tasks(self, tasks: Sequence[dict[str, Any]], shared: dict[str, Any] | None = None) -> list[UUID]:
        """shared: spec keys every task has (a run command, recording instructions), written once by the caller and
        merged into each task's spec one level deep (`{**shared, **spec}`): a key the task has, config_space
        included, replaces shared's whole value. Each task stores the merged spec, so next_task, the brief and
        spec_match read it as if every task had spelled it out."""
        self._require_decider()
        if shared is not None and not isinstance(shared, dict):
            raise ValidationFailed(["shared: must be an object"])
        if shared:  # a spec that is no object stays as it is, for the check below to report
            tasks = [{**t, "spec": {**shared, **t.get("spec", {})}} if isinstance(t.get("spec", {}), dict) else t
                     for t in tasks]
        problems: list[str] = []
        for i, t in enumerate(tasks):
            if not isinstance(t.get("title"), str) or not t["title"].strip():
                problems.append(f"tasks[{i}].title: required non-empty string")
            if not isinstance(t.get("spec", {}), dict):
                problems.append(f"tasks[{i}].spec: must be an object")
            tags = t.get("tags", [])
            if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
                problems.append(f"tasks[{i}].tags: must be a list of strings")
            elif CARD_TAG in tags:
                problems.append(f"tasks[{i}].tags: {_CARD_ONLY}")
        if problems:
            raise ValidationFailed(problems)
        ids: list[UUID] = []
        resolved_deps = [[self._rid(d, "task") for d in t.get("depends_on", [])] for t in tasks]
        with self._conn() as conn:
            for t, deps in zip(tasks, resolved_deps, strict=True):
                ids.append(self._create_task(conn, t, deps, {"shared_keys": sorted(shared)} if shared else {}))
        return ids

    def _create_task(self, conn: psycopg.Connection[Any], t: dict[str, Any], deps: Sequence[UUID | None] = (),
                     detail: dict[str, Any] | None = None) -> UUID:
        """Insert one open task, already validated, with its 'created' event."""
        row = conn.execute(
            "INSERT INTO benchbook.tasks(project_id,title,spec,tags,priority,depends_on,created_by,max_attempts)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (self.project_id, t["title"].strip(), Jsonb(t.get("spec", {})), list(t.get("tags", [])),
             int(t.get("priority", 0)), list(deps), self.agent, int(t.get("max_attempts", 3))),
        ).fetchone()
        assert row is not None
        tid: UUID = row["id"]
        self._event(conn, tid, "created", detail or {})
        return tid

    def shared_gap(self, tasks: Sequence[dict[str, Any]]) -> str | None:
        """A warning when tasks about to be created without shared have none of the keys the last create_tasks call
        with shared merged in (its 'created' events keep them): the SciFact lead's second call left out the run
        command and rules, and four tasks had to be cancelled and made again. Nothing is inherited silently: old
        rules mixed into new tasks unseen would be worse than a missing one."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT detail->'shared_keys' AS keys FROM benchbook.task_events WHERE project_id=%s"
                " AND event='created' AND detail ? 'shared_keys' ORDER BY id DESC LIMIT 1",
                (self.project_id,)).fetchone()
        keys = [k for k in (row["keys"] if row else None) or [] if isinstance(k, str)]
        if not keys or not tasks:
            return None
        specs: list[dict[str, Any]] = [s if isinstance(s := t.get("spec"), dict) else {} for t in tasks]
        if any(k in spec for spec in specs for k in keys):
            return None
        return (f"the previous create_tasks call shared {', '.join(keys)}; these tasks have none of them. Each call "
                "merges only its own shared: pass it again if these tasks need the same run command and rules")

    def _mark_expired(self, conn: psycopg.Connection[Any], task_id: UUID, owner: str | None, reason: str) -> bool:
        """Write the 'expired' event of the task's current lease, in its holder's name, unless one was written since
        the last 'claimed'. Every path that notices a run-out lease comes here (the exhaustion CTE in next_task
        inlines the same condition, _NO_EXPIRY_SINCE_CLAIM), so one lease expires once, whichever path saw it
        first: a takeover, exhaustion, the holder's heartbeat or its late complete_task. Callers hold the intent
        lock, so event ids follow the order of these writes."""
        row = conn.execute(
            "INSERT INTO benchbook.task_events(project_id,task_id,event,agent_id,detail,created_at)"
            " SELECT %(p)s, %(t)s, 'expired', %(owner)s, %(detail)s, clock_timestamp() WHERE " + _NO_EXPIRY_SINCE_CLAIM
            + " RETURNING id",
            {"p": self.project_id, "t": task_id, "owner": owner, "detail": Jsonb({"reason": reason})}).fetchone()
        return row is not None

    def _lease_lost(self, conn: psycopg.Connection[Any], task_id: UUID) -> LeaseLost:
        """The LeaseLost for a heartbeat or complete_task that found no live lease of this agent, saying which case
        it is. When the lease ran out and nobody took the task, the expiry is recorded here (the caller must commit
        before raising). Intents keep the general message: their release and renewal have their own rules."""
        ref = short("task", task_id)
        t = conn.execute("SELECT status, lease_owner, lease_expires_at, attempts, max_attempts,"
                         " 'intent' = ANY(tags) AS intent FROM benchbook.tasks WHERE project_id=%s AND id=%s",
                         (self.project_id, task_id)).fetchone()
        if t is None or t["intent"]:
            return LeaseLost(ref)
        if not conn.execute("SELECT 1 FROM benchbook.task_events WHERE task_id=%s AND event='claimed' AND agent_id=%s"
                            " LIMIT 1", (task_id, self.agent)).fetchone():
            holder = f"{t['lease_owner']} holds it" if t["status"] == "claimed" else f"the task is {t['status']}"
            return LeaseLost(ref, f"you never claimed {ref}, so you have no lease on it: {holder}. Do not discard "
                                  "results: record them without task_id")
        if t["status"] == "claimed" and t["lease_owner"] == self.agent:
            self._mark_expired(conn, task_id, self.agent, "lease expired")
            at = f"lease on {ref} ran out at {t['lease_expires_at']:%Y-%m-%d %H:%M:%S %Z}; nobody has taken it"
            if t["attempts"] >= t["max_attempts"]:  # not claimable again, and the next claim marks it failed
                return LeaseLost(ref, f"{at}, and it has no attempts left: complete_task now to record your summary "
                                      "(marked late); the next claim in the project marks it failed")
            return LeaseLost(ref, f"{at}: complete_task still records your summary (marked late), or claim_task "
                                  f"{ref} to take it back")
        if t["status"] == "claimed":
            ev = conn.execute("SELECT created_at FROM benchbook.task_events WHERE task_id=%s AND event='claimed'"
                              " ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
            when = f" at {ev['created_at']:%Y-%m-%d %H:%M:%S %Z}" if ev else ""
            return LeaseLost(ref, f"{ref} was taken over by {t['lease_owner']}{when} after your lease ran out; stop "
                                  "work on it. Do not discard results: record them without task_id")
        return LeaseLost(ref, f"lease lost on {ref}: the task is {t['status']}. Do not discard results: record them "
                              "without task_id")

    def _event(self, conn: psycopg.Connection[Any], task_id: UUID, event: str, detail: dict[str, Any],
               agent: str | None = None) -> int:
        """Returns the event's id."""
        # clock_timestamp(), not the transaction's start: a claim can wait for the task locks, and a takeover's time
        # (LeaseLost) is when it happened.
        row = conn.execute(
            "INSERT INTO benchbook.task_events(project_id,task_id,event,agent_id,detail,created_at)"
            " VALUES (%s,%s,%s,%s,%s,clock_timestamp()) RETURNING id",
            (self.project_id, task_id, event, agent if agent is not None else self.agent, Jsonb(detail)),
        ).fetchone()
        assert row is not None
        return int(row["id"])

    def lease_default(self) -> int:
        """settings.lease_seconds (default 900): the lease a claim gets when the caller names none."""
        with self._conn() as conn:
            return self._read_lease_default(conn)

    def _read_lease_default(self, conn: psycopg.Connection[Any]) -> int:
        row = conn.execute("SELECT settings->'lease_seconds' AS seconds FROM benchbook.projects WHERE id=%s",
                           (self.project_id,)).fetchone()
        assert row is not None
        seconds = _num(row["seconds"])
        return int(seconds) if seconds is not None and seconds >= 1 else 900

    def next_task(self, tags: Sequence[str] | None = None, lease_seconds: int | None = None,
                  spec_match: dict[str, Any] | None = None, task_id: str | UUID | None = None) -> Task | None:
        """Atomically claim the highest-priority claimable task (spec §10). None if nothing is claimable.
        Tasks whose spec.exclude_agents lists this agent are skipped (C4). A task with
        spec.distinct_agents_for = "<key>" is skipped when this agent already claimed another task with the
        same spec[<key>] (one agent cannot replicate the same origin twice). spec_match keeps only tasks
        whose spec contains the given JSON (jsonb @>). task_id claims that one task if it is claimable."""
        tid = self._rid(task_id, "task")
        if lease_seconds is not None and lease_seconds <= 0:
            raise BenchbookError("lease_seconds must be positive")
        if spec_match is not None and not isinstance(spec_match, dict):
            raise ValidationFailed(["spec_match: must be a JSON object"])
        with self._conn() as conn:
            # Lock the agent before selecting a task, so a parallel claim sees its
            # committed event even if it would lock a different task row.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
                         ("benchbook:task-claim:" + self.project_id, self.agent))
            # Exhaustion changes the state that piece restart and release read. Keep this update and the claim
            # in the same order as all other lease mutations for the project.
            self._lock_intents(conn)
            if lease_seconds is None:
                lease_seconds = self._read_lease_default(conn)
            # Exhausted tasks whose lease ran out become failed here; there is no scheduler (P8).
            conn.execute(
                """WITH f AS (
                     UPDATE benchbook.tasks SET status='failed', updated_at=statement_timestamp()
                     WHERE project_id=%(p)s AND status='claimed' AND lease_expires_at < statement_timestamp()
                       AND attempts >= max_attempts
                     RETURNING id, lease_owner)
                   INSERT INTO benchbook.task_events(project_id, task_id, event, agent_id, detail, created_at)
                   SELECT %(p)s, f.id, e.event, f.lease_owner, '{"reason":"lease expired, attempts exhausted"}',
                          clock_timestamp()
                   FROM f CROSS JOIN (VALUES ('expired'), ('failed')) e(event)
                   WHERE e.event = 'failed' OR """ + _NO_EXPIRY_SINCE_CLAIM.replace("%(t)s", "f.id") + """
                   ORDER BY f.id, e.event = 'failed'""",
                {"p": self.project_id},
            )
            row = conn.execute(
                """WITH c AS (
                     SELECT t.id, t.status AS prev_status, t.lease_owner AS prev_owner FROM benchbook.tasks t
                     WHERE t.project_id = %(p)s
                       AND (t.status = 'open' OR (t.status = 'claimed' AND t.lease_expires_at < statement_timestamp()))
                       AND t.attempts < t.max_attempts
                       AND (cardinality(%(tags)s::text[]) = 0 OR t.tags && %(tags)s::text[])
                       AND NOT coalesce(t.spec -> 'exclude_agents' ? %(me)s, false)
                       AND t.spec @> %(match)s::jsonb
                       AND (%(tid)s::uuid IS NULL OR t.id = %(tid)s::uuid)
                       AND NOT (t.spec ? 'distinct_agents_for' AND EXISTS (
                             SELECT 1 FROM benchbook.tasks o JOIN benchbook.task_events ev ON ev.task_id = o.id
                             WHERE o.project_id = t.project_id AND o.id <> t.id AND ev.event = 'claimed'
                               AND ev.agent_id = %(me)s
                               AND o.spec ->> 'distinct_agents_for' = t.spec ->> 'distinct_agents_for'
                               AND o.spec ->> (t.spec ->> 'distinct_agents_for')
                                   = t.spec ->> (t.spec ->> 'distinct_agents_for')))
                       AND NOT EXISTS (SELECT 1 FROM benchbook.tasks d
                                       WHERE d.id = ANY (t.depends_on) AND d.status <> 'done')
                     ORDER BY t.priority DESC, t.created_at
                     FOR UPDATE SKIP LOCKED
                     LIMIT 1)
                   UPDATE benchbook.tasks t
                   SET status = 'claimed', lease_owner = %(me)s,
                       lease_expires_at = statement_timestamp() + make_interval(secs => %(secs)s),
                       attempts = t.attempts + 1, updated_at = statement_timestamp()
                   FROM c WHERE t.id = c.id
                   RETURNING t.*, c.prev_status, c.prev_owner""",
                {"p": self.project_id, "tags": list(tags or []), "me": self.agent, "secs": lease_seconds,
                 "match": Jsonb(spec_match or {}), "tid": tid},
            ).fetchone()
            if row is None:
                return None
            prev_status, prev_owner = row.pop("prev_status"), row.pop("prev_owner")
            if prev_status == "claimed":
                self._mark_expired(conn, row["id"], prev_owner, "lease expired")
            self._event(conn, row["id"], "claimed", {"lease_seconds": lease_seconds, "attempt": row["attempts"]})
            return Task(**row)

    def claim_task(self, task_id: str | UUID, lease_seconds: int | None = None) -> Task:
        """Claim one task by id (the lead hands a specific task to a specific worker). Raises when it is
        not claimable by this agent (done, leased by someone else, excluded, or waiting on dependencies)."""
        t = self.next_task(lease_seconds=lease_seconds, task_id=task_id)
        if t is None:
            cur = self.get_task(task_id)
            who = f" by {cur.lease_owner}" if cur.status == "claimed" else ""
            raise Conflict(f"{cur.short_id} is not claimable by {self.agent}: status {cur.status}{who} "
                           f"(attempts {cur.attempts}/{cur.max_attempts}; exclusions and dependencies also apply)",
                           existing=cur.id, agent=cur.lease_owner)
        return t

    def create_intent(self, title: str, spec: dict[str, Any] | None = None, tags: Sequence[str] | None = None,
                      lease_seconds: int = 900, exclusive: Sequence[str] = (),
                      exclusive_paths: Sequence[str] = ()) -> Task:
        """Announce work you are about to do (C3): a task created already claimed by you, tagged 'intent'.
        Needs settings.worker_intents for workers. For each spec field named in `exclusive`, another live
        intent with the same value is a conflict (raises Conflict, CLI exit 2). Each field named in
        `exclusive_paths` holds a list of path globs (globs.py, a file escaped with globs.escape); another live
        intent whose same field can match a common path is a conflict too (path occupancy, docs/code-pieces.md)."""
        with self._intent_transaction() as conn:
            return self._create_intent(conn, title, spec, tags, lease_seconds, exclusive, exclusive_paths)

    def _create_intent(self, conn: psycopg.Connection[Any], title: str, spec: dict[str, Any] | None,
                       tags: Sequence[str] | None, lease_seconds: int, exclusive: Sequence[str],
                       exclusive_paths: Sequence[str]) -> Task:
        if self.role not in DECIDERS:
            project = conn.execute("SELECT settings FROM benchbook.projects WHERE id=%s", (self.project_id,)).fetchone()
            assert project is not None
            if not project["settings"].get("worker_intents"):
                raise PermissionDenied("intents are off for this project (settings.worker_intents=false)")
        if not isinstance(title, str) or not title.strip():
            raise ValidationFailed(["title: required non-empty string"])
        spec = dict(spec or {})
        if lease_seconds <= 0:
            raise BenchbookError("lease_seconds must be positive")
        tg = list(dict.fromkeys(["intent", *(tags or [])]))
        if CARD_TAG in tg:
            raise ValidationFailed([f"tags: {_CARD_ONLY}"])
        self._check_exclusive(conn, spec, exclusive, None)
        self._check_paths(conn, spec, exclusive_paths, None)
        row = conn.execute(
            "INSERT INTO benchbook.tasks(project_id,title,spec,tags,created_by,status,lease_owner,lease_expires_at,"
            "attempts,max_attempts) VALUES (%s,%s,%s,%s,%s,'claimed',%s,"
            "clock_timestamp() + make_interval(secs => %s),1,1)"
            " RETURNING *",
            (self.project_id, title.strip()[:500], Jsonb(spec), tg, self.agent, self.agent, lease_seconds),
        ).fetchone()
        assert row is not None
        self._event(conn, row["id"], "created", {"intent": True})
        self._event(conn, row["id"], "claimed", {"lease_seconds": lease_seconds, "attempt": 1})
        return Task(**row)

    def update_intent(self, task_id: str | UUID, spec_patch: dict[str, Any], lease_seconds: int | None = None,
                      exclusive: Sequence[str] = (), exclusive_paths: Sequence[str] = ()) -> Task:
        """Merge fields into the spec of your own live intent and optionally extend its lease. `exclusive` and
        `exclusive_paths` are checked against the other live intents as in create_intent."""
        tid = self._rid(task_id, "task")
        assert tid is not None
        with self._intent_transaction() as conn:
            return self._update_intent(conn, tid, spec_patch, lease_seconds, exclusive, exclusive_paths)

    def _update_intent(self, conn: psycopg.Connection[Any], task_id: UUID, spec_patch: dict[str, Any],
                       lease_seconds: int | None, exclusive: Sequence[str], exclusive_paths: Sequence[str]) -> Task:
        if lease_seconds is not None and lease_seconds <= 0:
            raise BenchbookError("lease_seconds must be positive")
        cur = conn.execute("SELECT * FROM benchbook.tasks WHERE project_id=%s AND id=%s AND status='claimed'"
                           " AND lease_owner=%s AND lease_expires_at > clock_timestamp()"
                           " AND 'intent' = ANY(tags) FOR UPDATE", (self.project_id, task_id, self.agent)).fetchone()
        if cur is None:
            raise LeaseLost(short("task", task_id))
        spec = {**cur["spec"], **spec_patch}
        self._check_exclusive(conn, spec, exclusive, task_id)
        self._check_paths(conn, spec, exclusive_paths, task_id)
        row = conn.execute(
            "UPDATE benchbook.tasks SET spec=%s, updated_at=clock_timestamp(),"
            " lease_expires_at = CASE WHEN %s::int IS NULL THEN lease_expires_at"
            " ELSE clock_timestamp() + make_interval(secs => %s::int) END WHERE id=%s RETURNING *",
            (Jsonb(spec), lease_seconds, lease_seconds, task_id)).fetchone()
        assert row is not None
        self._event(conn, task_id, "updated", {"spec": spec_patch})
        return Task(**row)

    def _check_exclusive(self, conn: psycopg.Connection[Any], spec: dict[str, Any], exclusive: Sequence[str],
                         own: UUID | None) -> None:
        for key in exclusive:
            if spec.get(key) is None:
                continue
            other = conn.execute(
                "SELECT id, lease_owner, title FROM benchbook.tasks WHERE project_id=%s AND status='claimed'"
                " AND lease_expires_at > clock_timestamp() AND 'intent' = ANY(tags) AND spec -> %s = %s::jsonb"
                " AND id IS DISTINCT FROM %s ORDER BY created_at LIMIT 1",
                (self.project_id, key, Jsonb(spec[key]), own)).fetchone()
            if other is not None:
                raise Conflict(f"{short('task', other['id'])} by {other['lease_owner']} is already working on this "
                               f"({key}): {other['title']}", existing=other["id"], agent=other["lease_owner"])

    def _check_paths(self, conn: psycopg.Connection[Any], spec: dict[str, Any], keys: Sequence[str],
                     own: UUID | None) -> None:
        """Path occupancy: the caller holds the intent advisory lock, so two intents cannot both pass this check
        and then both commit. Overlap is decided in Python (globs.first_overlap) over the live intents that hold
        the same field; their number is the number of pieces in flight."""
        for key in keys:
            mine = spec.get(key)
            if mine is None:
                continue
            problems = globs.invalid_patterns(mine)
            if problems:
                raise ValidationFailed([f"spec.{key}: {p}" for p in problems])
            if not mine:
                continue
            rows = conn.execute(
                "SELECT id, lease_owner, title, spec -> %s AS paths FROM benchbook.tasks WHERE project_id=%s"
                " AND status='claimed' AND lease_expires_at > clock_timestamp() AND 'intent' = ANY(tags)"
                " AND jsonb_typeof(spec -> %s) = 'array' AND id IS DISTINCT FROM %s ORDER BY created_at",
                (key, self.project_id, key, own)).fetchall()
            for other in rows:
                theirs = [p for p in other["paths"] if isinstance(p, str)]
                hit = globs.first_overlap(mine, theirs)
                if hit is not None:
                    path = f"{hit[0]}" if hit[0] == hit[1] else f"{hit[0]} and its {hit[1]} (both match {hit[2]})"
                    raise Conflict(f"{short('task', other['id'])} by {other['lease_owner']} already holds these paths"
                                   f" ({key}): {path}: {other['title']}", existing=other["id"],
                                   agent=other["lease_owner"])

    def my_intents(self) -> list[Task]:
        """Your live intents, newest first."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM benchbook.tasks WHERE project_id=%s AND status='claimed' AND lease_owner=%s"
                " AND lease_expires_at > now() AND 'intent' = ANY(tags) ORDER BY created_at DESC",
                (self.project_id, self.agent)).fetchall()
        return [Task(**r) for r in rows]

    def heartbeat(self, task_id: str | UUID, lease_seconds: int | None = None, *, attempt: int | None = None,
                  extend: bool = False, lock_wait: float | None = None) -> datetime:
        """Extend your live lease. LeaseLost once it has run out, even if nobody took the task since; its message says
        whether someone took the task over, and a run-out lease nobody took is recorded as expired.
        attempt: renew only the lease of that claim (Task.attempts), not a later claim of the same task by you.
        extend: never move the expiry earlier, so a lease claimed for longer, or a lease_seconds lowered meanwhile,
        does not shorten it (exp run's renewals). lock_wait: seconds to wait for the task locks before giving up
        with psycopg.errors.LockNotAvailable, so a renewal in the background cannot hang on another writer."""
        tid = self._rid(task_id, "task")
        assert tid is not None
        if lease_seconds is not None and lease_seconds <= 0:
            raise BenchbookError("lease_seconds must be positive")
        with self._conn() as conn:
            if lock_wait is not None:
                conn.execute("SELECT set_config('lock_timeout', %s, true)", (f"{max(1, int(lock_wait * 1000))}ms",))
            self._lock_intents(conn)
            if lease_seconds is None:
                lease_seconds = self._read_lease_default(conn)
            row = conn.execute(
                "UPDATE benchbook.tasks SET lease_expires_at = CASE WHEN %(extend)s"
                " THEN greatest(lease_expires_at, clock_timestamp() + make_interval(secs => %(secs)s))"
                " ELSE clock_timestamp() + make_interval(secs => %(secs)s) END, updated_at=clock_timestamp()"
                " WHERE project_id=%(p)s AND id=%(t)s AND status='claimed' AND lease_owner=%(me)s"
                " AND lease_expires_at > clock_timestamp()"
                " AND (%(attempt)s::int IS NULL OR attempts = %(attempt)s::int) RETURNING lease_expires_at",
                {"extend": extend, "secs": lease_seconds, "p": self.project_id, "t": tid, "me": self.agent,
                 "attempt": attempt},
            ).fetchone()
            if row is not None:
                self._event(conn, tid, "heartbeat", {})
                expires: datetime = row["lease_expires_at"]
                return expires
            if attempt is not None and (again := conn.execute(
                    "SELECT attempts FROM benchbook.tasks WHERE project_id=%s AND id=%s AND status='claimed'"
                    " AND lease_owner=%s AND attempts <> %s", (self.project_id, tid, self.agent, attempt)).fetchone()):
                ref = short("task", tid)
                raise LeaseLost(ref, f"the lease of your claim {attempt} of {ref} is over: you hold it now by claim "
                                     f"{again['attempts']}")
            lost = self._lease_lost(conn, tid)  # commits the expiry it may record; raising inside would roll it back
        raise lost

    def lease_left(self, task_id: str | UUID, attempt: int | None = None) -> float | None:
        """Seconds left on this agent's lease of the task by the database clock (negative once it ran out), None when
        the agent holds no lease on it (or, with attempt, holds it by a later claim). exp run times its heartbeats by
        it: the database may be on another machine, and the local clock can step."""
        tid = self._rid(task_id, "task")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT extract(epoch FROM lease_expires_at - clock_timestamp())::float8 AS left FROM benchbook.tasks"
                " WHERE project_id=%s AND id=%s AND status='claimed' AND lease_owner=%s"
                " AND (%s::int IS NULL OR attempts = %s::int)",
                (self.project_id, tid, self.agent, attempt, attempt)).fetchone()
        return None if row is None or row["left"] is None else float(row["left"])

    def complete_task(self, task_id: str | UUID, status: str = "done", summary: str = "") -> Task:
        """Finish a task you hold. A lease that ran out with nobody taking the task over still completes it: the
        expiry is recorded, the done/failed event says late, and the returned Task has late=True, so the work's
        summary is kept (DECISIONS.md, "Leases"). LeaseLost once another agent took it over or it is finished."""
        tid = self._rid(task_id, "task")
        assert tid is not None
        with self._intent_transaction() as conn:
            return self._complete_task(conn, tid, status, summary)

    def _complete_task(self, conn: psycopg.Connection[Any], task_id: UUID, status: str, summary: str) -> Task:
        if status not in ("done", "failed"):
            raise BenchbookError("status must be done or failed")
        if len(summary) > 1000:
            raise ValidationFailed(["summary: at most 1000 characters; details belong in records"])
        cur = conn.execute(
            "SELECT lease_expires_at, lease_expires_at <= clock_timestamp() AS ran_out, 'intent' = ANY(tags) AS intent"
            " FROM benchbook.tasks WHERE project_id=%s AND id=%s AND status='claimed' AND lease_owner=%s FOR UPDATE",
            (self.project_id, task_id, self.agent)).fetchone()
        if cur is None:
            raise self._lease_lost(conn, task_id)  # not this agent's lease: nothing to record
        late = bool(cur["ran_out"]) and not cur["intent"]
        if late:
            self._mark_expired(conn, task_id, self.agent, "lease expired")
        row = conn.execute(
            "UPDATE benchbook.tasks SET status=%s, summary=%s, lease_expires_at=NULL, updated_at=clock_timestamp()"
            " WHERE project_id=%s AND id=%s RETURNING *",
            (status, summary or None, self.project_id, task_id),
        ).fetchone()
        assert row is not None  # the row is locked above
        detail: dict[str, Any] = {"summary": summary}
        if late:
            detail.update(late=True, expired_at=cur["lease_expires_at"].isoformat())
        self._event(conn, task_id, status, detail)
        return Task(**row, late=late)

    def cancel_task(self, task_id: str | UUID, reason: str) -> Task:
        self._require_decider()
        tid = self._rid(task_id, "task")
        assert tid is not None
        with self._intent_transaction() as conn:
            card = conn.execute("SELECT t.spec ->> 'piece' AS piece FROM benchbook.tasks t WHERE t.project_id=%s"
                                f" AND t.id=%s AND {IS_CARD}", (self.project_id, tid)).fetchone()
            if card is not None:  # a piece that comes after it would wait for good
                raise BenchbookError(f"{short('task', tid)} is a piece of the plan: benchbook plan cancel "
                                     f"{card['piece']}")
            return self._cancel_task(conn, tid, reason)

    def _cancel_task(self, conn: psycopg.Connection[Any], task_id: UUID, reason: str, **detail: Any) -> Task:
        self._require_decider()
        row = conn.execute(
            "UPDATE benchbook.tasks SET status='cancelled', lease_expires_at=NULL, updated_at=clock_timestamp()"
            " WHERE project_id=%s AND id=%s AND status IN ('open','claimed') RETURNING *",
            (self.project_id, task_id),
        ).fetchone()
        if row is None:
            raise BenchbookError(f"{short('task', task_id)} is not open or claimed")
        self._event(conn, task_id, "cancelled", {"reason": reason, **detail})
        return Task(**row)

    def get_task(self, task_id: str | UUID) -> Task:
        tid = self._rid(task_id, "task")
        with self._conn() as conn:
            return Task(**conn.execute("SELECT * FROM benchbook.tasks WHERE id=%s", (tid,)).fetchone())

    def list_tasks(self, status: str | None = None, limit: int = 100) -> list[Task]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM benchbook.tasks WHERE project_id=%s AND (%s::text IS NULL OR status=%s)"
                " ORDER BY created_at LIMIT %s", (self.project_id, status, status, limit)).fetchall()
        return [Task(**r) for r in rows]

    # ------------------------------------------------------------------ experiments

    def _validate_config(self, cfg: Any, schema: bool = True) -> dict[str, Any]:
        """The config as stored, checked against the pack and, with schema, settings.config_schema as stored now
        (record_experiment checks the schema itself, inside its transaction; history reads do not check it)."""
        if not isinstance(cfg, dict):
            raise ValidationFailed(["config: must be a JSON object"])
        canonical_json(cfg)  # validates JSON values, including ignored keys
        try:
            encoded = json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as e:
            raise ValidationFailed([f"config: {e}"]) from e
        stored: dict[str, Any] = json.loads(encoded)
        self.pack.validate("experiment.config", stored, "config")
        problems = []
        config_depth = depth(stored)
        if config_depth > self.pack.config_max_depth:
            problems.append(f"config: nesting depth {config_depth} exceeds {self.pack.config_max_depth}")
        size = len(encoded.encode("utf-8"))
        if size > self.pack.config_max_bytes:
            problems.append(f"config: {size} bytes serialised, limit {self.pack.config_max_bytes}")
        if problems:
            raise ValidationFailed(problems)
        if schema:
            with self._conn() as conn:
                self._check_schema(conn, stored)
        return stored

    def _check_schema(self, conn: psycopg.Connection[Any], cfg: dict[str, Any]) -> None:
        """Check a config against settings.config_schema as stored now, read on conn. A long-lived handle (the MCP
        server keeps one per agent) must not use the schema it was opened with, and record_experiment calls this
        after taking the project lock update_settings takes, so a schema change and a record are serialized: a record
        checked against the old schema cannot commit after the new one. JSON Schema false (nothing is valid) is a
        schema; only a missing one checks nothing."""
        row = conn.execute("SELECT settings->'config_schema' AS cs, settings ? 'config_schema' AS has"
                           " FROM benchbook.projects WHERE id=%s", (self.project_id,)).fetchone()
        cs = row["cs"] if row and row["has"] else None
        cached = self._schema
        if cs != cached[0] or type(cs) is not type(cached[0]):  # False == 0 and {} != None: compare types too
            cached = self._schema = (cs, Draft202012Validator(cs) if cs is not None else None)
        if cached[1] is not None:
            check(cached[1], cfg, "config")

    def _key(self, cfg: dict[str, Any], code_ref: str | None) -> str:
        return dedup_key(cfg, code_ref, self.pack.dedup_ignore)

    def check_tried(self, config: dict[str, Any], code_ref: str | None = None) -> TriedResult:
        """Call before running an evaluation. Exact matches mean: pick a different config (or a new seed
        when replicating on purpose)."""
        cfg = self._validate_config(config)
        key = self._key(cfg, code_ref)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, author, seed, run_status, outcome, primary_value, notes, created_at"
                " FROM benchbook.experiments_valid WHERE project_id=%s AND dedup_key=%s"
                " ORDER BY created_at DESC LIMIT 20", (self.project_id, key)).fetchall()
            agg = conn.execute(
                "SELECT count(DISTINCT seed) FILTER (WHERE run_status='ok') AS reps, best_value"
                " FROM benchbook.experiments_valid e LEFT JOIN benchbook.v_tried t USING (project_id, dedup_key)"
                " WHERE e.project_id=%s AND e.dedup_key=%s GROUP BY best_value",
                (self.project_id, key)).fetchone()
            if rows:
                conn.execute(
                    "INSERT INTO benchbook.dedup_hits(project_id,kind,dedup_key,existing_id,agent_id)"
                    " VALUES (%s,'avoided',%s,%s,%s)", (self.project_id, key, rows[0]["id"], self.agent))
            # An invalidated original still holds its seed: a new run of it is stored as its repeat (DECISIONS.md).
            # Say so before the GPU time is spent.
            inval = conn.execute(
                "SELECT e.id, e.author, e.seed, e.run_status, e.outcome, e.primary_value, e.notes, e.created_at"
                " FROM benchbook.experiments e WHERE e.project_id=%s AND e.dedup_key=%s AND e.run_status='ok'"
                " AND NOT EXISTS (SELECT 1 FROM benchbook.experiments_valid v WHERE v.id = e.id)"
                " ORDER BY e.created_at DESC LIMIT 20", (self.project_id, key)).fetchall()
            # Refuse mode keeps one valid run per seed: a valid repeat of an invalidated original refuses the next.
            held = {} if not inval or self.pack.dedup_mode == "notify" else {
                r["seed"]: r["id"] for r in conn.execute(
                    "SELECT DISTINCT ON (seed) id, seed FROM benchbook.experiments e WHERE project_id=%s"
                    " AND dedup_key=%s AND run_status='ok' AND duplicate_of IS NOT NULL"
                    " AND EXISTS (SELECT 1 FROM benchbook.experiments_valid v WHERE v.id = e.id)"
                    " ORDER BY seed, created_at, id", (self.project_id, key)).fetchall()}
        note = None
        if inval:
            seeds = sorted({"none" if r["seed"] is None else str(r["seed"]) for r in inval})
            note = (f"{len(inval)} invalidated run(s) of this exact config and code_ref exist "
                    f"(seeds {', '.join(seeds)}); ")
            if self.pack.dedup_mode == "notify":
                note += ("recording the same config, code_ref and seed again is stored and reported as a repeat "
                         "of the invalidated run (duplicate_of).")
            else:
                note += ("recording the same config, code_ref and seed again is stored as a repeat "
                         "of the invalidated run (duplicate_of).")
                for s, rid in sorted(held.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
                    note += (f" Seed {'none' if s is None else s} already has a valid repeat, "
                             f"{short('experiment', rid)}, which refuses another record until it is invalidated too.")
        return TriedResult(dedup_key=key, exact=[ExperimentSummary(**r) for r in rows],
                           replicates=int(agg["reps"]) if agg else 0,
                           best_value=agg["best_value"] if agg else None,
                           invalidated=[ExperimentSummary(**r) for r in inval], note=note)

    def experiments(self, config: dict[str, Any], code_ref: str | None = None, *,
                    include_invalidated: bool = False) -> list[ExperimentRecord]:
        """Every experiment with this config and code_ref, by seed (NULL last) then recording time, with no limit:
        check_tried is the before-running check and returns the 20 latest. Invalidated runs are left out unless
        include_invalidated. A read: nothing is logged in dedup_hits."""
        key = self._key(self._validate_config(config, schema=False), code_ref)  # a read of what was recorded
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM (SELECT e.id, e.author, e.seed, e.run_status, e.outcome, e.primary_value, e.metrics,"
                " e.notes, e.trace_ref, e.duplicate_of, e.created_at,"
                " NOT EXISTS (SELECT 1 FROM benchbook.experiments_valid v WHERE v.id = e.id) AS invalidated"
                " FROM benchbook.experiments e WHERE e.project_id=%s AND e.dedup_key=%s) x"
                " WHERE %s OR NOT invalidated ORDER BY seed NULLS LAST, created_at, id",
                (self.project_id, key, include_invalidated)).fetchall()
        return [ExperimentRecord(**r) for r in rows]

    def record_experiment(self, config: dict[str, Any], metrics: dict[str, Any] | None = None,
                          run_status: str = "ok", seed: int | None = None, code_ref: str | None = None,
                          notes: str | None = None, artifacts: list[dict[str, Any]] | None = None,
                          task_id: str | UUID | None = None, trace_ref: dict[str, Any] | None = None,
                          duration_ms: int | None = None, tokens: int | None = None,
                          cost_usd: float | None = None, *, auto_task: bool = True,
                          _receipt_id: UUID | None = None) -> RecordResult:
        """Call right after every evaluation, failures included. The server computes the outcome (§6.3).
        An ok run whose config, code_ref and seed were already recorded is refused (id None) or, when the pack
        sets dedup_mode = "notify", stored with duplicate_of naming the first such run. In refuse mode a run whose
        original was invalidated is stored as its repeat too, unless a valid repeat of it exists (that repeat is
        then duplicate_of of the refusal): one valid ok run per config, code_ref and seed. The hook spool supplies
        its receipt as the experiment id, so retries of one delivery return the first write even in notify mode.
        Without task_id the experiment belongs to the one task this agent holds a lease on, if there is exactly one;
        auto_task=False records it with no task instead (exp run settles the task before its command starts)."""
        cfg = self._validate_config(config, schema=False)  # the schema is checked under the project lock below
        metrics = dict(metrics or {})
        problems: list[str] = []
        if run_status not in RUN_STATUSES:
            problems.append(f"run_status: must be one of {', '.join(RUN_STATUSES)}")
        try:
            self.pack.validate("experiment.metrics", metrics, "metrics")
        except ValidationFailed as e:
            problems += e.problems
        if run_status == "ok":
            problems += [f"metrics.{m}: required when run_status is ok (pack {self.pack.name})"
                         for m in self.pack.ok_metrics_required if m not in metrics]
        for k, v in metrics.items():
            if isinstance(v, float) and not math.isfinite(v):
                problems.append(f"metrics.{k}: NaN/Infinity not allowed; use run_status='invalid' and explain in notes")
        if notes is not None and len(notes) > 2000:
            problems.append(f"notes: {len(notes)} characters, limit 2000")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            problems.append("seed: must be an integer")
        arts = list(artifacts or [])
        problems += [f"artifacts{''.join(f'[{p}]' for p in e.absolute_path)}: {e.message}"
                     for e in _ARTIFACTS.iter_errors(arts)]
        if problems:
            raise ValidationFailed(problems)
        tid = self._rid(task_id, "task") if task_id is not None else self._only_lease() if auto_task else None
        key = self._key(cfg, code_ref)
        pm, direction = self.project.primary_metric, self.project.metric_direction
        value = _num(metrics.get(pm)) if (pm and run_status == "ok") else None

        notify = self.pack.dedup_mode == "notify"
        original: UUID | None = None  # the earlier run this one repeats (in refuse mode: an invalidated one)

        with self._conn() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.project_id,))
            if _receipt_id is not None and (receipt := self._experiment_receipt(conn, _receipt_id)) is not None:
                return receipt
            self._check_schema(conn, cfg)
            if run_status == "ok":
                original = self._original(conn, key, seed)
                if original is not None and not notify and (held := self._refuse_target(conn, original)) is not None:
                    return self._reject(conn, key, held)
            if run_status != "ok":
                outcome = "failed"
            elif value is None:
                outcome = "unscored"
            else:
                # Settings are re-read: calibration (another process) may have changed the epsilon.
                prow = conn.execute("SELECT settings, improve_epsilon FROM benchbook.projects WHERE id=%s",
                                    (self.project_id,)).fetchone()
                pk = prow["settings"].get("partition_key")
                part = partition_text(cfg.get(pk)) if pk else None
                best = self._baseline(conn, prow["settings"], part)
                eps = partition_epsilon(prow["settings"], part, prow["improve_epsilon"])
                if best is None:
                    outcome = "improved"
                else:
                    better = value > best + eps if direction == "max" else value < best - eps
                    worse = value < best - eps if direction == "max" else value > best + eps
                    outcome = "improved" if better else ("worse" if worse else "no_change")

            def insert(duplicate_of: UUID | None) -> Any:
                return conn.execute(
                    """INSERT INTO benchbook.experiments(id,project_id,author,task_id,config,code_ref,dedup_key,seed,
                         run_status,metrics,primary_value,outcome,notes,artifacts,trace_ref,duration_ms,tokens,
                         cost_usd,duplicate_of) VALUES (COALESCE(%s,gen_random_uuid()),%s,%s,%s,%s,%s,%s,%s,%s,
                                                       %s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       RETURNING id""",
                    (_receipt_id, self.project_id, self.agent, tid, Jsonb(cfg), code_ref, key, seed, run_status,
                     Jsonb(metrics), value, outcome, notes, Jsonb(arts),
                     Jsonb(trace_ref) if trace_ref is not None else None, duration_ms, tokens, cost_usd,
                     duplicate_of),
                ).fetchone()

            try:
                with conn.transaction():
                    r = insert(original)
            except psycopg.errors.UniqueViolation as e:
                if e.diag.constraint_name == "experiments_pkey" and _receipt_id is not None:
                    if (receipt := self._experiment_receipt(conn, _receipt_id)) is not None:
                        return receipt
                    raise
                # Only a writer that skipped the advisory lock (a direct INSERT) gets its original in between.
                original = self._original(conn, key, seed)
                if original is None:
                    return self._reject(conn, key, None)
                if not notify and (held := self._refuse_target(conn, original)) is not None:
                    return self._reject(conn, key, held)
                r = insert(original)
            if original is not None:
                conn.execute("INSERT INTO benchbook.dedup_hits(project_id,kind,dedup_key,existing_id,agent_id)"
                             " VALUES (%s,'notified',%s,%s,%s)", (self.project_id, key, original, self.agent))
        notice = None
        if original is not None:
            notice = (f"same config, code_ref and seed as {short('experiment', original)}; recorded anyway "
                      f"(pack {self.pack.name}: dedup_mode notify)" if notify else
                      f"same config, code_ref and seed as {short('experiment', original)}, which was invalidated; "
                      "recorded as its repeat")
        return RecordResult(id=r["id"], outcome=outcome, is_new_best=outcome == "improved",
                            duplicate_of=original, dedup_key=key, primary_value=value, notice=notice)

    def _experiment_receipt(self, conn: psycopg.Connection[Any], receipt_id: UUID) -> RecordResult | None:
        row = conn.execute(
            "SELECT project_id, author, dedup_key, outcome, duplicate_of, primary_value"
            " FROM benchbook.experiments WHERE id=%s", (receipt_id,)
        ).fetchone()
        if row is None:
            return None
        if row["project_id"] != self.project_id or row["author"] != self.agent:
            raise PermissionDenied("the experiment receipt belongs to another project or agent")
        return RecordResult(id=receipt_id, outcome=row["outcome"], is_new_best=False, duplicate_of=row["duplicate_of"],
                            dedup_key=row["dedup_key"], primary_value=row["primary_value"])

    def live_leases(self) -> list[Task]:
        """Tasks this agent holds a live lease on, intents excluded."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM benchbook.tasks WHERE project_id=%s AND status='claimed' AND lease_owner=%s"
                " AND lease_expires_at > now() AND NOT ('intent' = ANY(tags)) ORDER BY created_at",
                (self.project_id, self.agent)).fetchall()
        return [Task(**r) for r in rows]

    def _only_lease(self) -> UUID | None:
        """The task an experiment recorded without task_id belongs to: the one task this agent holds (U3)."""
        leases = self.live_leases()
        return leases[0].id if len(leases) == 1 else None

    def _baseline(self, conn: psycopg.Connection[Any], settings: dict[str, Any], part: str | None) -> float | None:
        """The value a new result is compared with in its partition (C1): the best verified improvement, or the best
        single run before anything is verified or with settings.outcome_baseline='best' (results.next_baseline)."""
        from .results import next_baseline

        d = conn.execute("SELECT metric_direction FROM benchbook.projects WHERE id=%s", (self.project_id,)).fetchone()
        return next_baseline(conn, self.project_id, settings, part, d is None or d["metric_direction"] != "min")[0]

    def baseline(self, partition: str | None = None) -> tuple[float | None, float]:
        """(baseline value, epsilon) that record_experiment would use for this partition right now."""
        with self._conn() as conn:
            prow = conn.execute("SELECT settings, improve_epsilon FROM benchbook.projects WHERE id=%s",
                                (self.project_id,)).fetchone()
            return (self._baseline(conn, prow["settings"], partition),
                    partition_epsilon(prow["settings"], partition, prow["improve_epsilon"]))

    def _original(self, conn: psycopg.Connection[Any], key: str, seed: int | None) -> UUID | None:
        """The ok run with this key and seed that is not itself a repeat: at most one (the unique indexes)."""
        r = conn.execute(
            "SELECT id FROM benchbook.experiments WHERE project_id=%s AND dedup_key=%s"
            " AND seed IS NOT DISTINCT FROM %s::bigint AND run_status='ok' AND duplicate_of IS NULL",
            (self.project_id, key, seed)).fetchone()
        return None if r is None else r["id"]

    def _refuse_target(self, conn: psycopg.Connection[Any], original: UUID) -> UUID | None:
        """Refuse mode: the run that refuses a new ok run with the original's config, code_ref and seed, or None to
        store the new run as the original's repeat. A valid original refuses; once it is invalidated, a valid repeat
        of it refuses (the earliest, though refuse mode never stores a second); with neither, nothing does."""
        r = conn.execute(
            "SELECT id FROM benchbook.experiments e WHERE project_id=%s AND (id=%s OR duplicate_of=%s)"
            " AND EXISTS (SELECT 1 FROM benchbook.experiments_valid v WHERE v.id = e.id)"  # its * predates duplicate_of
            " ORDER BY duplicate_of IS NOT NULL, created_at, id LIMIT 1",
            (self.project_id, original, original)).fetchone()
        return None if r is None else r["id"]

    def _reject(self, conn: psycopg.Connection[Any], key: str, existing: UUID | None) -> RecordResult:
        conn.execute("INSERT INTO benchbook.dedup_hits(project_id,kind,dedup_key,existing_id,agent_id)"
                     " VALUES (%s,'rejected',%s,%s,%s)", (self.project_id, key, existing, self.agent))
        return RecordResult(id=None, outcome=None, is_new_best=False, duplicate_of=existing, dedup_key=key)

    # ------------------------------------------------------------------ claims, links, sources

    def propose_claim(self, kind: str, statement: str, payload: dict[str, Any] | None = None,
                      tags: Sequence[str] | None = None, task_id: str | UUID | None = None,
                      evidence: Sequence[tuple[str | UUID, str]] | None = None) -> ClaimResult:
        """Propose a claim. An identical statement returns duplicate_of, and the evidence is attached to the
        existing claim instead (independent evidence counts as replication, §9.3)."""
        return self._propose_claim(kind, statement, payload, tags, task_id, evidence)

    def _propose_claim(self, kind: str, statement: str, payload: dict[str, Any] | None = None,
                       tags: Sequence[str] | None = None, task_id: str | UUID | None = None,
                       evidence: Sequence[tuple[str | UUID, str]] | None = None, *,
                       _dedup_hash: str | None = None) -> ClaimResult:
        problems = []
        if kind not in self.pack.claim_kinds:
            problems.append(f"kind: {kind!r} is not one of {', '.join(self.pack.claim_kinds)}")
        statement = (statement or "").strip()
        if not 1 <= len(statement) <= 500:
            problems.append(f"statement: must be 1-500 characters (got {len(statement)})")
        payload = dict(payload or {})
        if kind in self.pack.claim_kinds:
            try:
                self.pack.validate(f"claim.{kind}", payload, "payload")
            except ValidationFailed as e:
                problems += e.problems
        try:
            canonical_json(payload)
        except ValidationFailed as e:
            problems += e.problems
        ev = []
        for i, item in enumerate(evidence or []):
            if not (isinstance(item, (list, tuple)) and len(item) == 2):
                problems.append(f"evidence[{i}]: must be [id, relation]")
                continue
            if item[1] not in RELATIONS:
                problems.append(f"evidence[{i}].relation: must be one of {', '.join(RELATIONS)}")
                continue
            ev.append(item)
        if problems:
            raise ValidationFailed(problems)
        tid = self._rid(task_id, "task")
        resolved = [(self.resolve(i), rel) for i, rel in ev]
        h = _dedup_hash if _dedup_hash is not None else statement_hash(statement)
        with self._conn() as conn:
            r = conn.execute(
                "INSERT INTO benchbook.claims(project_id,kind,statement,statement_hash,payload,tags,author,task_id)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (project_id, statement_hash) DO NOTHING RETURNING id",
                (self.project_id, kind, statement, h, Jsonb(payload), list(tags or []), self.agent, tid),
            ).fetchone()
            dup = None
            if r is None:
                dup = conn.execute("SELECT id FROM benchbook.claims WHERE project_id=%s AND statement_hash=%s",
                                   (self.project_id, h)).fetchone()["id"]
            cid: UUID | None = r["id"] if r else dup
            assert cid is not None
            links = [self._link(conn, k, i, rel, "claim", cid, None) for (k, i), rel in resolved]
        return ClaimResult(id=cid, duplicate_of=dup, link_ids=links)

    def _link(self, conn: psycopg.Connection[Any], st: str, sid: UUID, rel: str, dt: str, did: UUID,
              note: str | None) -> UUID:
        if st not in ("claim", "experiment", "source", "task") or dt not in ("claim", "experiment", "source", "task"):
            raise BenchbookError("links connect claims, experiments, sources and tasks")
        if sid == did:
            raise BenchbookError("a record cannot link to itself")
        r = conn.execute(
            "INSERT INTO benchbook.links(project_id,src_type,src_id,relation,dst_type,dst_id,note,author)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (project_id, src_id, relation, dst_id) DO NOTHING"
            " RETURNING id", (self.project_id, st, sid, rel, dt, did, note, self.agent)).fetchone()
        if r is None:
            r = conn.execute("SELECT id FROM benchbook.links WHERE project_id=%s AND src_id=%s AND relation=%s"
                             " AND dst_id=%s", (self.project_id, sid, rel, did)).fetchone()
        assert r is not None
        return r["id"]  # type: ignore[no-any-return]

    def link(self, src: str | UUID, relation: str, dst: str | UUID, note: str | None = None) -> UUID:
        if relation not in RELATIONS:
            raise ValidationFailed([f"relation: must be one of {', '.join(RELATIONS)}"])
        if note is not None and len(note) > 500:
            raise ValidationFailed(["note: at most 500 characters"])
        kinds = ("claim", "experiment", "source", "task")
        st, sid = self.resolve(src, kinds)
        dt, did = self.resolve(dst, kinds)
        with self._conn() as conn:
            return self._link(conn, st, sid, relation, dt, did, note)

    def add_source(self, uri: str, title: str | None = None, locator: str | None = None,
                   sha256: str | None = None) -> UUID:
        if not uri:
            raise ValidationFailed(["uri: required"])
        with self._conn() as conn:
            r = conn.execute("INSERT INTO benchbook.sources(project_id,uri,title,locator,sha256,author)"
                             " VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                             (self.project_id, uri, title, locator, sha256, self.agent)).fetchone()
        return r["id"]  # type: ignore[no-any-return]

    # ------------------------------------------------------------------ decisions

    def claim_status(self, claim_id: str | UUID) -> str:
        cid = self._rid(claim_id, "claim")
        with self._conn() as conn:
            r = conn.execute("SELECT status FROM benchbook.v_claim_status WHERE id=%s", (cid,)).fetchone()
        return str(r["status"])

    def decide(self, target: str | UUID, new_status: str, oracle: str, rationale: str,
               evidence_ids: Sequence[str | UUID] = (), oracle_detail: dict[str, Any] | None = None,
               force: bool = False, baseline_ids: Sequence[str | UUID] | None = None) -> Decision:
        """Write a status transition (orchestrator/human only, P2). Claims: §6.1 graph. Experiments:
        only 'invalidated'. 'verified' needs a non-LLM oracle and evidence (P4); oracle 'rerun' also needs
        the replication rule (§6.1). force=True permits a transition outside the claim state graph.
        baseline_ids (verified by rerun, replication rule only): the runs of the configuration the claim says it
        beats; the reruns are compared with their mean instead of payload.baseline or the default baseline."""
        self._require_decider()
        base_ids = self._baseline_ids(baseline_ids, new_status, oracle)
        problems = []
        if oracle not in ORACLES:
            problems.append(f"oracle: must be one of {', '.join(ORACLES)}")
        if not rationale or len(rationale) > 1000:
            problems.append("rationale: required, at most 1000 characters")
        if problems:
            raise ValidationFailed(problems)
        tkind, tid = self.resolve(target, ["claim", "experiment"])
        if base_ids and tkind != "claim":
            raise ValidationFailed(["baseline_ids: only for a claim's verified decision by oracle rerun"])
        if oracle == "environment" and tkind != "experiment":
            raise ValidationFailed(["oracle: environment (the run's environment spoiled it) only invalidates an "
                                    "experiment; a claim needs another oracle"])
        resolved, missing = self._resolve_all(evidence_ids)
        if missing:
            if tkind == "claim" and new_status == "verified" and oracle == "rerun":
                with self._conn() as conn:  # every cause at once, as for evidence that resolves (W5)
                    raise InvalidTransition(self._evidence_problems(
                        conn, {eid for kind, eid in resolved if kind == "experiment"}, list(missing)))
            raise NotFound("; ".join(missing.values()))
        ev = [eid for _, eid in resolved]
        if tkind == "experiment":
            if new_status != "invalidated":
                raise InvalidTransition("the only decision on an experiment is 'invalidated'")
        else:
            if new_status not in CLAIM_STATUSES:
                raise InvalidTransition(f"claim status must be one of {', '.join(CLAIM_STATUSES)}")
            if new_status == "verified":
                if oracle not in NON_LLM_ORACLES:
                    raise InvalidTransition(f"verified needs a non-LLM oracle ({', '.join(NON_LLM_ORACLES)}); "
                                            "an LLM judgement can reach 'supported' at most (P4)")
                if not ev:
                    raise InvalidTransition("verified needs at least one evidence id")
        with self._conn() as conn:
            # Share the experiment writer's lock so invalidation, outcome calculation, and
            # decision validation each observe the results of the preceding writer.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.project_id,))
            last = conn.execute(
                "SELECT new_status, created_at FROM benchbook.decisions"
                " WHERE project_id=%s AND target_id=%s AND target_type=%s"
                " ORDER BY created_at DESC, id DESC LIMIT 1", (self.project_id, tid, tkind)).fetchone()
            if tkind == "claim":
                cur = last["new_status"] if last else "proposed"
                if new_status not in TRANSITIONS.get(cur, set()) and not force:
                    raise InvalidTransition(f"{cur} -> {new_status} is outside the claim state graph; pass force=True "
                                            "if you mean it")
                if new_status == "verified" and self.pack.verify.rule == "all_pass":
                    self._check_not_implementer(conn, tid)  # whatever the oracle, human included
                if new_status == "verified" and oracle == "rerun":
                    check = self._check_rerun(conn, tid, {eid for kind, eid in resolved if kind == "experiment"},
                                              base_ids)
                    oracle_detail = {**(oracle_detail or {}), "rerun_check": check}
            r = conn.execute(
                "INSERT INTO benchbook.decisions(project_id,target_type,target_id,new_status,oracle,oracle_detail,"
                "rationale,evidence_ids,decided_by,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                "greatest(clock_timestamp(), %s::timestamptz + interval '1 microsecond')) RETURNING *",
                (self.project_id, tkind, tid, new_status, oracle, Jsonb(oracle_detail or {}), rationale, ev,
                 self.agent, last["created_at"] if last else None)).fetchone()
        return Decision(**{k: r[k] for k in Decision.model_fields})

    @contextmanager
    def judging(self, claim: str | UUID) -> Iterator[None]:
        """Hold claim's judgement lock while a caller reads its status and writes the decision that status calls for
        (check verify's step 5), on a connection of its own; supersede_open takes it for each target, so a claim is
        never superseded between that read and that write. Held across several transactions of other connections,
        which take only the project lock: supersede_open takes every judgement lock before the project lock, so
        nobody holds the project lock while waiting for a judgement lock."""
        cid = self._rid(claim, "claim")
        with self._conn() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_JUDGING_LOCK, str(cid)))
            yield

    def supersede_open(self, by: str | UUID, targets: Sequence[str | UUID], rationale: str) -> list[UUID]:
        """Decide `superseded` (oracle none: a replacement, not a judgement) for each target claim that is still
        proposed or inconclusive (SUPERSEDABLE) once the decision lock is held, and link `by` supersedes it; a target
        decided anything else in the meantime is left as it is, and nothing is superseded when `by` is not in
        SUPERSEDERS then (refuted, retracted or superseded itself). Orchestrator or human only, as every decision (P2).
        One transaction for all of them, which waits for a judgement in progress of any target (judging). Returns the
        claims it superseded."""
        self._require_decider()
        if not rationale or len(rationale) > 1000:
            raise ValidationFailed(["rationale: required, at most 1000 characters"])
        bid = self._rid(by, "claim")
        assert bid is not None
        ids = [t for t in dict.fromkeys(self.resolve(ref, ["claim"])[1] for ref in targets) if t != bid]
        done: list[UUID] = []
        with self._conn() as conn:
            for tid in sorted(ids):  # one order for every caller; before the project lock (judging)
                conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_JUDGING_LOCK, str(tid)))
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.project_id,))  # decide's lock

            def last_of(claim: UUID) -> Any:
                return conn.execute(
                    "SELECT new_status, created_at FROM benchbook.decisions"
                    " WHERE project_id=%s AND target_id=%s AND target_type='claim'"
                    " ORDER BY created_at DESC, id DESC LIMIT 1", (self.project_id, claim)).fetchone()

            own = last_of(bid)
            if (own["new_status"] if own else "proposed") not in SUPERSEDERS:
                return []
            for tid in ids:
                last = last_of(tid)
                if (last["new_status"] if last else "proposed") not in SUPERSEDABLE:
                    continue
                conn.execute(
                    "INSERT INTO benchbook.decisions(project_id,target_type,target_id,new_status,oracle,oracle_detail,"
                    "rationale,evidence_ids,decided_by,created_at) VALUES (%s,'claim',%s,'superseded','none',%s,%s,"
                    "'{}',%s,greatest(clock_timestamp(), %s::timestamptz + interval '1 microsecond'))",
                    (self.project_id, tid, Jsonb({"superseded_by": str(bid)}), rationale, self.agent,
                     last["created_at"] if last else None))
                self._link(conn, "claim", bid, "supersedes", "claim", tid, None)
                done.append(tid)
        return done

    def check_rerun(self, claim: str | UUID, evidence_ids: Sequence[str | UUID],
                    baseline_ids: Sequence[str | UUID] | None = None) -> dict[str, Any]:
        """What decide(claim, "verified", "rerun", evidence_ids=...) would check, without writing anything: the
        rerun_check it would store, or the InvalidTransition it would raise. check verify asks before it writes the
        'supported' step, so a refused rerun does not leave a claim half decided."""
        cid = self._rid(claim, "claim")
        assert cid is not None
        base_ids = self._baseline_ids(baseline_ids, "verified", "rerun")
        resolved, missing = self._resolve_all(evidence_ids)
        with self._conn() as conn:
            if self.pack.verify.rule == "all_pass":
                self._check_not_implementer(conn, cid)
            experiments = {eid for kind, eid in resolved if kind == "experiment"}
            if missing:
                raise InvalidTransition(self._evidence_problems(conn, experiments, list(missing)))
            return self._check_rerun(conn, cid, experiments, base_ids)

    def _baseline_ids(self, ids: Sequence[str | UUID] | None, new_status: str, oracle: str) -> set[UUID] | None:
        """Resolve decide's baseline_ids, which only a verified decision by oracle rerun under the replication rule
        compares with."""
        if ids is None:
            return None
        applies = new_status == "verified" and oracle == "rerun" and self.pack.verify.rule == "replication"
        if not ids and not applies:
            return None  # an MCP client's [] for the optional list, on a decision that compares with no baseline
        if not applies:
            raise ValidationFailed([f"baseline_ids: only for a claim's verified decision by oracle rerun under the "
                                    f"replication rule (pack {self.pack.name}: rule {self.pack.verify.rule}; this "
                                    f"decision: {new_status} by {oracle})"])
        if not ids:
            raise ValidationFailed(["baseline_ids: empty; leave it out (None) for the default baseline"])
        found, missing = self._resolve_all(ids, ["experiment"])
        if missing:
            raise ValidationFailed([f"baseline_ids: {why}" for why in missing.values()])
        return {i for _, i in found}

    def _resolve_all(self, refs: Sequence[str | UUID], kinds: Sequence[str] | None = None) -> tuple[
            list[tuple[str, UUID]], dict[str, str]]:
        """Resolve every ref, keeping going past one that does not resolve: the resolved (kind, id) pairs, and each
        ref that did not with why, so a caller can report them all at once."""
        found: list[tuple[str, UUID]] = []
        missing: dict[str, str] = {}
        for ref in refs:
            try:
                found.append(self.resolve(ref, kinds))
            except (NotFound, Ambiguous) as e:
                missing[str(ref)] = str(e)
        return found, missing

    def completion_attempts(self, claim: str | UUID) -> dict[str, Any] | None:
        """A completion claim's piece, commit, implementers and status, and the valid finished attempts of that piece
        at that commit, oldest first (attempt_summary). None for a claim of another kind."""
        cid = self._rid(claim, "claim")
        assert cid is not None
        with self._conn() as conn:
            info = self._completion(conn, cid)
            if info is None:
                return None
            st = conn.execute("SELECT status FROM benchbook.v_claim_status WHERE id=%s", (cid,)).fetchone()
            return {**info, "implementers": sorted(info["implementers"]), "status": st["status"],
                    "attempts": self._attempts(conn, info["piece"], info["commit"]),
                    "not_new": self._not_new(conn, info)}

    def _completion(self, conn: psycopg.Connection[Any], claim_id: UUID) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT c.kind, c.author, c.payload, a.role AS author_role FROM benchbook.claims c"
            " LEFT JOIN benchbook.agents a ON a.project_id = c.project_id AND a.id = c.author"
            " WHERE c.project_id=%s AND c.id=%s", (self.project_id, claim_id)).fetchone()
        if row is None or row["kind"] != "completion":
            return None
        payload: dict[str, Any] = row["payload"]
        piece, commit = payload.get("piece"), payload.get("commit")
        impl = implementers(row["author"], row["author_role"], payload.get("reported_by"))
        if isinstance(piece, str) and isinstance(commit, str):
            # Every completion of the same piece and commit adds whom it reports: a second claim, written by anyone,
            # can add a name to the set and never take one out (docs/code.md, "Who the implementer is").
            others = conn.execute(
                "SELECT c.author, c.payload -> 'reported_by' AS reported_by, a.role AS author_role"
                " FROM benchbook.claims c"
                " LEFT JOIN benchbook.agents a ON a.project_id = c.project_id AND a.id = c.author"
                " WHERE c.project_id = %s AND c.kind = 'completion' AND c.id <> %s"
                " AND ((c.payload ->> 'piece' = %s AND c.payload ->> 'commit' = %s) OR c.tags @> %s)",
                (self.project_id, claim_id, piece, commit, [f"piece:{piece}", f"commit:{commit}"])).fetchall()
            impl |= {reporter_of(r["author"], r["author_role"], r["reported_by"]) for r in others}
        return {"piece": piece, "commit": commit, "implementers": impl,
                "reporter": reporter_of(row["author"], row["author_role"], payload.get("reported_by"))}

    def _attempts(self, conn: psycopg.Connection[Any], piece: Any, commit: Any) -> list[dict[str, Any]]:
        rows = conn.execute(
            # a run with uncommitted changes did not test the commit it names: it is no attempt of that commit
            "SELECT id, author, metrics FROM benchbook.experiments_valid WHERE project_id=%s AND run_status='ok'"
            " AND config ->> 'piece' = %s AND code_ref = %s"
            " AND metrics -> 'worktree_dirty' IS DISTINCT FROM 'true'::jsonb ORDER BY created_at, id",
            (self.project_id, piece, commit)).fetchall()
        return [attempt_summary(r["id"], r["author"], r["metrics"]) for r in rows]

    def _not_new(self, conn: psycopg.Connection[Any], info: dict[str, Any]) -> str | None:
        """Why the claim's commit is no new work of its reports, None when it may be: from the decisions check verify
        stored on each report's attempt (verify._not_new), in every attempt of the piece at the commit, valid or
        not and finished or not: the decision is the report's, not the run's, so a run that failed in its
        environment keeps it, and a later run that knows no start (check verify --claim) does not drop it.
        An empty commit is no one's work. Otherwise the claim is held when one of its reporter's reports started
        after the commit and none started before it: agents of one type share a reporter name and so a claim, and
        one that made the commit is the claim's implementer, whoever else of that type reported it later."""
        rows = conn.execute(
            "SELECT metrics FROM benchbook.experiments WHERE project_id = %s AND config ->> 'piece' = %s"
            " AND code_ref = %s AND (metrics ? 'commit_not_new' OR metrics ? 'commit_new_for')"
            " ORDER BY created_at, id", (self.project_id, info["piece"], info["commit"])).fetchall()
        marks: list[tuple[str | None, Any, Any]] = [
            (why if isinstance(why := m.get("commit_not_new"), str) and why else None, m.get("commit_not_new_for"),
             m.get("commit_new_for")) for r in rows if isinstance(m := r["metrics"], dict)]
        if empty := next((why for why, holds_for, _ in marks if why and holds_for is None), None):
            return empty
        if any(new_for == info["reporter"] for _, _, new_for in marks):
            return None
        return next((why for why, holds_for, _ in marks if why and holds_for == info["reporter"]), None)

    def _check_not_implementer(self, conn: psycopg.Connection[Any], claim_id: UUID) -> None:
        info = self._completion(conn, claim_id)
        if info is not None and self.agent in info["implementers"]:
            raise InvalidTransition(
                f"{self.agent} is the implementer of this completion ({', '.join(sorted(info['implementers']))}): an "
                "implementer cannot verify its own completion, by any oracle. Another lead or a person decides.")

    def _check_rerun(self, conn: psycopg.Connection[Any], claim_id: UUID, experiment_ids: set[UUID],
                     baseline_ids: set[UUID] | None = None) -> dict[str, Any]:
        """The pack's [verify] rule: all_pass for completions (code pack), replication otherwise."""
        if self.pack.verify.rule == "all_pass":
            return self._check_all_pass(conn, claim_id, experiment_ids)
        return self._check_replication(conn, claim_id, experiment_ids, baseline_ids)

    def _evidence_problems(self, conn: psycopg.Connection[Any], ids: set[UUID], unresolved: Sequence[str] = ()) -> str:
        """Why rerun evidence is not one configuration's valid successful runs, by id and cause. unresolved: refs given
        as evidence that name no record."""
        rows = conn.execute(
            "SELECT e.id, e.run_status, e.dedup_key, v.id IS NOT NULL AS valid FROM benchbook.experiments e"
            " LEFT JOIN benchbook.experiments_valid v ON v.id = e.id WHERE e.project_id=%s AND e.id = ANY(%s)"
            " ORDER BY e.created_at, e.id", (self.project_id, list(ids))).fetchall()
        parts: list[str] = []
        missing = [short("experiment", i) for i in ids - {r["id"] for r in rows}] + list(unresolved)
        if missing:
            parts.append("not experiments of this project: " + ", ".join(missing))
        if failed := [r for r in rows if r["run_status"] != "ok"]:
            parts.append("not successful: " + ", ".join(f"{short('experiment', r['id'])} ({r['run_status']})"
                                                      for r in failed))
        if invalid := [r for r in rows if not r["valid"]]:
            parts.append("invalidated: " + ", ".join(short("experiment", r["id"]) for r in invalid))
        usable = [r for r in rows if r["run_status"] == "ok" and r["valid"]]
        keys = Counter(r["dedup_key"] for r in usable)
        if len(keys) > 1:
            top = keys.most_common(1)[0][0]
            parts.append("another config or code_ref than the rest: "
                         + ", ".join(short("experiment", r["id"]) for r in usable if r["dedup_key"] != top))
        why = "; ".join(parts) if parts else "no experiment evidence given"
        return (f"rerun evidence must be valid successful runs of one config and code_ref, the claim's original: "
                f"{why}. Holdout and baseline runs belong in baseline_ids or the rationale, not in the evidence.")

    def _default_baseline(self, conn: psycopg.Connection[Any], out: dict[str, Any], key: str, before: datetime,
                          pk: str | None, part: str | None, maximize: bool, min_seeds: int) -> tuple[float | None, str]:
        """The baseline when neither the decision nor the claim names one: among the other configurations' valid ok
        runs in the original's partition recorded before the original, the best mean of a configuration with at
        least rerun_min_seeds distinct seeds (an established result, as the claim itself must be to be verified),
        else the best single run. Runs recorded later do not count, so deciding later cannot move the baseline.
        A better single run of an unreplicated configuration left out is kept as set_aside (DECISIONS.md)."""
        # The runs are read once and averaged here, with the _mean the evidence gets: averages in SQL rounded
        # (float8 -> numeric keeps 15 digits, so a baseline equal to the claim came out lower) or overflowed (avg of
        # float8), and per-configuration id lists re-read every candidate for each configuration.
        rows = conn.execute(
            "SELECT id, dedup_key, seed, primary_value FROM benchbook.experiments_valid"
            " WHERE project_id=%(p)s AND run_status='ok' AND primary_value IS NOT NULL AND dedup_key <> %(key)s"
            " AND created_at < %(t)s AND (%(pk)s::text IS NULL OR config ->> %(pk)s IS NOT DISTINCT FROM %(part)s)"
            " ORDER BY created_at, id",
            {"p": self.project_id, "key": key, "t": before, "pk": pk, "part": part}).fetchall()

        def better(a: float, b: float) -> bool:
            return a > b if maximize else a < b

        configs: dict[str, dict[str, Any]] = {}
        for r in rows:
            v = float(r["primary_value"])
            c = configs.setdefault(r["dedup_key"], {"best": v, "best_id": r["id"], "seeds": {}, "ids": []})
            if better(v, c["best"]):  # the earliest run wins a tie
                c["best"], c["best_id"] = v, r["id"]
            if r["seed"] is not None:  # a run without a seed is in neither n nor the mean; it can be the best run
                c["seeds"].setdefault(r["seed"], []).append(v)
                c["ids"].append(r["id"])
        # A configuration's mean is over its per-seed means, as its n counts seeds: a seed run several times (notify
        # mode, a repeat of an invalidated run) counts once.
        for c in configs.values():
            c["n"] = len(c["seeds"])
            c["mean"] = _mean(_mean(vs) for vs in c["seeds"].values()) if c["seeds"] else None

        def top(cands: list[dict[str, Any]], field: str) -> dict[str, Any] | None:
            best: dict[str, Any] | None = None
            for c in cands:
                if best is None or better(c[field], best[field]):
                    best = c
            return best

        # A mean needs a seeded run: with a rerun_min_seeds of 0 (stored before settings were checked) a
        # configuration without one would otherwise count as replicated, with no mean.
        replicated = top([c for c in configs.values() if c["n"] >= min_seeds and c["mean"] is not None], "mean")
        if replicated is None:
            single = top(list(configs.values()), "best")
            if single is None:
                return None, "best earlier result"
            out.update(baseline_n=1, baseline_id=str(single["best_id"]), baseline_runs=[str(single["best_id"])])
            return single["best"], "best earlier result"
        out.update(baseline_n=replicated["n"], baseline_key=next(k for k, c in configs.items() if c is replicated),
                   baseline_runs=[str(i) for i in replicated["ids"]])
        single = top([c for c in configs.values() if c["n"] < min_seeds], "best")
        if single is not None and better(single["best"], replicated["mean"]):
            out["set_aside"] = {"id": str(single["best_id"]), "value": single["best"]}
        return replicated["mean"], "best replicated config before the original"

    def _named_baseline(self, conn: psycopg.Connection[Any], ids: set[UUID], key: str, pk: str | None,
                        part: str | None) -> list[dict[str, Any]]:
        """The runs decide's baseline_ids names, checked: valid successful runs of one other configuration (one
        dedup_key, not the evidence's) in the original's partition. InvalidTransition lists what does not fit."""
        rows = conn.execute(
            "SELECT e.id, e.dedup_key, e.seed, e.primary_value, e.run_status, e.config, v.id IS NOT NULL AS valid"
            " FROM benchbook.experiments e LEFT JOIN benchbook.experiments_valid v ON v.id = e.id"
            " WHERE e.project_id=%s AND e.id = ANY(%s) ORDER BY e.created_at, e.id",
            (self.project_id, list(ids))).fetchall()
        problems = [f"{short('experiment', r['id'])} is not a successful run with a primary value"
                    for r in rows if r["run_status"] != "ok" or _num(r["primary_value"]) is None]
        problems += [f"{short('experiment', r['id'])} is invalidated" for r in rows if not r["valid"]]
        keys = Counter(r["dedup_key"] for r in rows)
        if len(keys) > 1:
            top = keys.most_common(1)[0][0]
            problems.append("they are not one configuration (one config and code_ref): "
                            + ", ".join(short("experiment", r["id"]) for r in rows if r["dedup_key"] != top)
                            + " differ from the rest")
        if key in keys:
            problems.append("they are the evidence's own configuration; name the runs of the configuration the claim "
                            "says it beats")
        if pk:
            problems += [f"{short('experiment', r['id'])} is in partition {partition_text(r['config'].get(pk))}, the "
                         f"original in {part}" for r in rows
                         if isinstance(r["config"], dict) and partition_text(r["config"].get(pk)) != part]
        if problems:
            raise InvalidTransition("baseline_ids: " + "; ".join(problems))
        return [{**r, "primary_value": float(r["primary_value"])} for r in rows]

    def _check_all_pass(self, conn: psycopg.Connection[Any], claim_id: UUID,
                        experiment_ids: set[UUID]) -> dict[str, Any]:
        """A completion is verified by re-runs, not by its implementer's word or its own runs (docs/code.md):
        at least min_runs cited attempts of the piece at the commit, by agents other than the implementer
        (min_authors counts the implementer), that ran every declared check (metrics.checks_declared: a --checks run
        of some is partial) and passed them all, with guard_weakened and checks_changed false (T04: tests only
        added do not count; an attempt from before guard_weakened is read by guard_touched).
        And no valid finished attempt of that piece and commit, cited or not, anyone's, failed a check, weakened a
        test or changed [checks]: a commit that weakened a test is not verified by a green re-run, and runs
        that disagree are a person's call."""
        human = "a person decides with oracle human (benchbook decide CLAIM verified --oracle human --as human)"
        info = self._completion(conn, claim_id)
        if info is None:
            raise InvalidTransition(f"pack {self.pack.name} verifies only completion claims by rerun (rule all_pass); "
                                    f"for this claim {human}")
        piece, commit, impl = info["piece"], info["commit"], info["implementers"]
        at = f"{piece} at {str(commit)[:12]}"
        attempts = self._attempts(conn, piece, commit)
        by_id = {a["id"]: a for a in attempts}
        if not experiment_ids or not experiment_ids <= set(by_id):
            raise InvalidTransition(f"rerun evidence must be valid finished attempts of {at} "
                                    "(config.piece and code_ref of the completion)")
        if touched := [a for a in attempts if a["guard_weakened"] is True or a["checks_changed"] is True]:
            files = sorted({f for a in touched for f in a["weakened_files"]})
            what = (f"changed guarded files in a way that can weaken them ({', '.join(files[:10])}"
                    f"{' ...' if len(files) > 10 else ''})" if files else "ran fewer tests or touched a guarded path")
            if any(a["checks_changed"] is True for a in touched):
                what = (what + " and " if files else "") + "changed [checks]"
            raise InvalidTransition(f"the commit of {at} {what} (attempt "
                                    f"{', '.join(short('experiment', a['id']) for a in touched)}): a re-run cannot "
                                    f"verify it, however green; {human}")
        if why_not := self._not_new(conn, info):
            raise InvalidTransition(f"the commit of {at} is no new work of the report ({why_not}): a re-run cannot "
                                    f"show that the reported work was done, however green; {human}")
        if failed := [a for a in attempts if not a["passed"]]:
            raise InvalidTransition(
                "not every attempt of " + at + " passed: " + ", ".join(
                    f"{short('experiment', a['id'])} by {a['author']}" for a in failed)
                + f" failed. Runs that disagree do not verify; decide inconclusive or refuted, or {human}")
        pol = self.pack.verify
        # A run marked `via` happened in the implementer's checkout. The Bash hook records it as `hook`, so the
        # author alone does not show whose run it was: it never counts as independent (its failure still blocks).
        independent = [by_id[e] for e in experiment_ids
                       if by_id[e]["author"] not in impl and by_id[e]["via"] is None and by_id[e]["complete"]
                       and by_id[e]["guard_weakened"] is False and by_id[e]["checks_changed"] is False]
        authors = {a["author"] for a in independent}
        if len(independent) < pol.min_runs or len(authors) + 1 < pol.min_authors:
            raise InvalidTransition(
                f"rule all_pass needs >= {pol.min_runs} passing re-run(s) of every declared check of {at} by "
                f">= {pol.min_authors - 1} agent(s) other than the implementer ({', '.join(sorted(impl))}), with "
                f"guard_weakened and checks_changed false; the evidence has {len(independent)} by {len(authors)} "
                f"({', '.join(sorted(authors)) or 'none'}). The implementer's own runs do not count, nor do runs "
                f"recorded from its checkout (check run, the Bash hook), nor runs of only some checks (--checks); "
                f"run benchbook check verify as another agent, or {human}")
        return {"rule": "all_pass", "piece": piece, "commit": commit, "implementers": sorted(impl),
                "runs": len(independent), "authors": sorted(authors), "attempts": len(attempts)}

    def _check_replication(self, conn: psycopg.Connection[Any], claim_id: UUID,
                           experiment_ids: set[UUID], baseline_ids: set[UUID] | None = None) -> dict[str, Any]:
        """Check the evidence mean and require independent reruns to also beat the baseline for an improvement."""
        prow = conn.execute("SELECT settings, improve_epsilon, primary_metric, metric_direction FROM benchbook.projects"
                            " WHERE id=%s", (self.project_id,)).fetchone()
        assert prow is not None
        st = prow["settings"]  # re-read: another process may have changed the thresholds
        runs = conn.execute(
            "SELECT id, dedup_key, author, seed, primary_value FROM benchbook.experiments_valid"
            " WHERE project_id=%s AND id=ANY(%s) AND run_status='ok'",
            (self.project_id, list(experiment_ids))).fetchall()
        if not runs or len(runs) != len(experiment_ids) or len({run["dedup_key"] for run in runs}) != 1:
            raise InvalidTransition(self._evidence_problems(conn, experiment_ids))
        original = conn.execute(
            """WITH prior AS (
                  SELECT evidence_ids FROM benchbook.decisions
                  WHERE project_id=%(project)s AND target_id=%(claim)s
                    AND target_type='claim' AND new_status='supported'
                  ORDER BY created_at DESC, id DESC LIMIT 1
                ), cited AS (
                  SELECT e.id, e.dedup_key, e.author, e.created_at, e.config, e.code_ref FROM benchbook.experiments e
                  JOIN prior p ON e.id=ANY(p.evidence_ids)
                  WHERE e.project_id=%(project)s AND e.run_status='ok'
                ), original_candidates AS (
                  SELECT * FROM cited
                  UNION ALL
                  SELECT e.id, e.dedup_key, e.author, e.created_at, e.config, e.code_ref FROM benchbook.experiments e
                  JOIN benchbook.links l ON l.project_id=e.project_id AND l.src_id=e.id
                  WHERE e.project_id=%(project)s AND e.run_status='ok' AND l.src_type='experiment'
                    AND l.dst_type='claim' AND l.dst_id=%(claim)s AND l.relation='supports'
                    AND NOT EXISTS (SELECT 1 FROM cited)
                )
                SELECT id, author, created_at, config, code_ref FROM original_candidates WHERE dedup_key=%(key)s
                ORDER BY created_at, id LIMIT 1""",
            {"project": self.project_id, "claim": claim_id, "key": runs[0]["dedup_key"]}).fetchone()
        if original is None:
            raise InvalidTransition("rerun evidence must match the config and code reference of an original "
                                    "supporting experiment for the claim.")
        min_seeds, min_authors = int(st.get("rerun_min_seeds", 3)), int(st.get("rerun_min_authors", 2))
        seeds = {run["seed"] for run in runs if run["seed"] is not None}
        authors = {run["author"] for run in runs}
        independent = [run for run in runs if run["author"] != original["author"]]
        if len(seeds) < min_seeds or len(authors) < min_authors or not independent:
            raise InvalidTransition(
                f"rerun oracle needs >= {min_seeds} distinct seeds and >= {min_authors} distinct authors "
                f"including a rerun by someone other than {original['author']}; "
                f"got {len(seeds)} seeds, {len(authors)} authors. Create a replication task.")
        out: dict[str, Any] = {"n": len(runs), "seeds": len(seeds), "authors": sorted(authors),
                               "original": str(original["id"])}
        crow = conn.execute("SELECT kind, payload FROM benchbook.claims WHERE id=%s", (claim_id,)).fetchone()
        assert crow is not None
        payload: dict[str, Any] = crow["payload"]
        measurement = payload.get("measurement") is True
        result = crow["kind"] == "result"
        if baseline_ids and (prow["primary_metric"] is None or measurement):
            raise ValidationFailed(["baseline_ids: this claim is not compared with a baseline ("
                                    + ("the project has no primary metric" if prow["primary_metric"] is None
                                       else "payload.measurement states a reproduced value") + ")"])
        if prow["primary_metric"] is None:
            if measurement or result:
                raise InvalidTransition("a reproduced measurement needs a project primary metric")
            return out  # unscored project: nothing to compare
        if any(_num(r["primary_value"]) is None for r in runs):
            raise InvalidTransition(f"rerun oracle compares values: every evidence run needs "
                                    f"{prow['primary_metric']}")
        mean, rerun_mean = _mean(r["primary_value"] for r in runs), _mean(r["primary_value"] for r in independent)
        out.update(mean=mean, rerun_mean=rerun_mean)
        if measurement or result:
            stated_mean = _num(payload.get("mean"))
            if stated_mean is None or not math.isclose(stated_mean, mean, rel_tol=1e-12, abs_tol=1e-15):
                raise InvalidTransition(f"payload.mean must match the experiment evidence mean {mean:.12g}; "
                                        f"got {payload.get('mean')!r}")
        if result:
            partition = partition_text(original["config"].get(st.get("partition_key") or "partition"))
            origin = payload.get("origin")
            if (payload.get("partition") != partition or payload.get("code_ref") != original["code_ref"]
                    or (origin is not None and str(origin).lower() != str(original["id"]))):
                raise InvalidTransition("result payload partition, code_ref and origin must match the "
                                        "original experiment")
        if measurement:
            out["measurement"] = True
            return out
        pk = st.get("partition_key")
        part = partition_text(original["config"].get(pk)) if pk and isinstance(original["config"], dict) else None
        eps = max(partition_epsilon(st, part, prow["improve_epsilon"]), _num(payload.get("epsilon")) or 0.0)
        maximize = prow["metric_direction"] == "max"
        base, source = _num(payload.get("baseline")), "claim payload.baseline"
        if baseline_ids:
            named = self._named_baseline(conn, baseline_ids, runs[0]["dedup_key"], pk, part)
            base, source = _mean(r["primary_value"] for r in named), "decision baseline_ids"
            ids = [str(r["id"]) for r in named]
            out.update(baseline_ids=ids, baseline_runs=ids, baseline_n=len(named))
            if (paired := _paired(runs, named, maximize)) is not None:
                out["paired"] = paired
        elif base is None:
            base, source = self._default_baseline(conn, out, runs[0]["dedup_key"], original["created_at"], pk, part,
                                                  maximize, min_seeds)
        if base is None:
            raise InvalidTransition(
                "rerun oracle compares the reruns with a baseline and there is none: no earlier result with another "
                "config" + (f" in partition {part}" if part else "") + " and no numeric payload.baseline on the "
                "claim. Record a baseline run first, or set payload.measurement=true if the claim only states a "
                "reproduced value.")

        def beats(v: float) -> bool:
            return v > base + eps if maximize else v < base - eps

        out.update(baseline=base, baseline_source=source, epsilon=eps)
        if not beats(mean) or not beats(rerun_mean):
            raise InvalidTransition(_refusal(out, len(runs), min_seeds), check=out)
        return out

    # ------------------------------------------------------------------ reads

    def get(self, ref: str | UUID) -> dict[str, Any]:
        kind, rid = self.resolve(ref)
        with self._conn() as conn:
            rec = conn.execute(psql.SQL("SELECT * FROM benchbook.{} WHERE id=%s").format(psql.Identifier(TABLE[kind])),
                               (rid,)).fetchone()
            out: dict[str, Any] = {"kind": kind, "id": short(kind, rid), "record": rec}
            if kind in ("claim", "experiment", "source", "task"):
                out["links_out"] = [
                    {"id": short("link", lk["id"]), "relation": lk["relation"],
                     "dst": short(lk["dst_type"], lk["dst_id"]), "note": lk["note"], "author": lk["author"]}
                    for lk in conn.execute("SELECT * FROM benchbook.links WHERE src_id=%s ORDER BY created_at", (rid,))]
                out["links_in"] = [
                    {"id": short("link", lk["id"]), "relation": lk["relation"],
                     "src": short(lk["src_type"], lk["src_id"]), "note": lk["note"], "author": lk["author"]}
                    for lk in conn.execute("SELECT * FROM benchbook.links WHERE dst_id=%s ORDER BY created_at", (rid,))]
            if kind in ("claim", "experiment"):
                out["decisions"] = [
                    {"id": short("decision", d["id"]), "status": d["new_status"], "oracle": d["oracle"],
                     "by": d["decided_by"], "rationale": d["rationale"], "at": d["created_at"],
                     **({"against": against} if d["oracle"] == "rerun" and d["new_status"] == "verified"
                        and (against := baseline_text(_rerun_check(d["oracle_detail"]))) else {})}
                    for d in conn.execute("SELECT * FROM benchbook.decisions WHERE target_id=%s ORDER BY created_at",
                                          (rid,))]
            if kind == "claim":
                out["status"] = conn.execute("SELECT * FROM benchbook.v_claim_status WHERE id=%s", (rid,)).fetchone()
            if kind == "experiment":
                out["invalidated"] = any(d["status"] == "invalidated" for d in out["decisions"])
            if kind == "task":
                out["events"] = conn.execute(
                    "SELECT event, agent_id, detail, created_at FROM benchbook.task_events"
                    " WHERE task_id=%s ORDER BY id",
                    (rid,)).fetchall()
        return jsonable(out)  # type: ignore[no-any-return]

    def status(self) -> dict[str, Any]:
        p = self.project_id
        with self._conn() as conn:
            best = conn.execute(
                "SELECT id, author, primary_value, created_at FROM benchbook.v_best WHERE project_id=%s ORDER BY"
                " CASE WHEN %s = 'min' THEN primary_value ELSE -primary_value END, created_at LIMIT 1",
                (p, self.project.metric_direction)).fetchone()
            partitions = conn.execute(
                "SELECT partition, primary_value AS best, id, author FROM benchbook.v_best WHERE project_id=%s"
                " AND partition IS NOT NULL ORDER BY partition", (p,)).fetchall()
            exp = conn.execute(
                "SELECT count(*) AS total, count(*) FILTER (WHERE run_status='ok') AS ok,"
                " count(*) FILTER (WHERE outcome='improved') AS improved FROM benchbook.experiments"
                " WHERE project_id=%s",
                (p,)).fetchone()
            inval = conn.execute("SELECT count(DISTINCT target_id) AS n FROM benchbook.decisions WHERE project_id=%s"
                                 " AND new_status='invalidated'", (p,)).fetchone()["n"]
            dd = conn.execute("SELECT rejected, avoided FROM benchbook.v_dedup_savings WHERE project_id=%s",
                              (p,)).fetchone()
            claims = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, count(*) AS n FROM benchbook.v_claim_status WHERE project_id=%s GROUP BY status", (p,))}
            tasks = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, count(*) AS n FROM benchbook.tasks WHERE project_id=%s GROUP BY status", (p,))}
            claimable = conn.execute("SELECT count(*) AS n FROM benchbook.v_open_tasks WHERE project_id=%s",
                                     (p,)).fetchone()["n"]
            active = [r["agent"] for r in conn.execute(
                "SELECT agent FROM benchbook.v_agent_stats WHERE project_id=%s"
                " AND last_active_at > now() - interval '15 minutes' AND role <> 'harness' ORDER BY agent", (p,))]
        pr = self.project
        out: dict[str, Any] = jsonable({
            "project": p, "goal": pr.goal, "metric": pr.primary_metric, "direction": pr.metric_direction,
            "best": None if best is None else {"id": short("experiment", best["id"]), "value": best["primary_value"],
                                               "author": best["author"], "at": best["created_at"]},
            "experiments": {**exp, "invalidated": inval},
            "dedup": dd, "claims": claims, "tasks": {**tasks, "claimable": claimable}, "active_agents": active,
        })
        if partitions:
            out["partitions"] = [{"partition": r["partition"], "best": r["best"], "id": short("experiment", r["id"]),
                                  "author": r["author"]} for r in partitions]
        return out

    def search(self, text: str | None = None, kind: str | None = None, status: str | None = None,
               tags: Sequence[str] | None = None, limit: int = 20,
               all_tags: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """One-line summaries ending with the record's tags (an experiment carries its task's tags).
        kind: claim|experiment|task or a claim kind (hypothesis, ...). status: claim status, task status or
        experiment outcome, or several separated by commas. tags: records with any of these tags; all_tags: records
        with every one of them."""
        limit = max(1, min(int(limit), 200))
        like = f"%{text}%" if text else None
        statuses = [x.strip() for x in status.split(",")] if status is not None else None
        tg = list(tags or [])
        at = list(all_tags or [])
        claim_kind = kind if kind in self.pack.claim_kinds else None
        want = {"claim"} if claim_kind else ({kind} if kind else {"claim", "experiment", "task"})
        out: list[dict[str, Any]] = []
        with self._conn() as conn:
            if "claim" in want:
                for r in conn.execute(
                    "SELECT id, kind, status, statement, n_support, n_refute, tags, created_at"
                    " FROM benchbook.v_claim_status"
                    " WHERE project_id=%(p)s AND (%(l)s::text IS NULL OR statement ILIKE %(l)s)"
                    " AND (%(k)s::text IS NULL OR kind=%(k)s) AND (%(s)s::text[] IS NULL OR status=ANY(%(s)s))"
                    " AND (cardinality(%(t)s::text[])=0 OR tags && %(t)s::text[])"
                    " AND (cardinality(%(a)s::text[])=0 OR tags @> %(a)s::text[])"
                    " ORDER BY created_at DESC LIMIT %(n)s",
                    {"p": self.project_id, "l": like, "k": claim_kind, "s": statuses, "t": tg, "a": at, "n": limit}):
                    out.append({"id": short("claim", r["id"]), "kind": "claim", "at": r["created_at"],
                                "tags": list(r["tags"] or []),
                                "line": f"[{r['status']}] {r['kind']}: {r['statement']} "
                                        f"(+{r['n_support']}/-{r['n_refute']})" + _tag_suffix(r["tags"])})
            if "experiment" in want:
                for r in conn.execute(
                    "SELECT e.id, e.author, e.outcome, e.primary_value, e.config, e.notes, t.tags, e.created_at"
                    " FROM benchbook.experiments_valid e LEFT JOIN benchbook.tasks t ON t.id = e.task_id"
                    " WHERE e.project_id=%(p)s AND (%(l)s::text IS NULL OR e.notes ILIKE %(l)s"
                    "   OR e.config::text ILIKE %(l)s) AND (%(s)s::text[] IS NULL OR e.outcome=ANY(%(s)s))"
                    " AND (cardinality(%(t)s::text[])=0 OR t.tags && %(t)s::text[])"
                    " AND (cardinality(%(a)s::text[])=0 OR t.tags @> %(a)s::text[])"
                    " ORDER BY e.created_at DESC LIMIT %(n)s",
                    {"p": self.project_id, "l": like, "s": statuses, "t": tg, "a": at, "n": limit}):
                    val = "" if r["primary_value"] is None else f" {r['primary_value']:.6g}"
                    out.append({"id": short("experiment", r["id"]), "kind": "experiment", "at": r["created_at"],
                                "tags": list(r["tags"] or []),
                                "line": f"{r['outcome']}{val} by {r['author']}: {config_line(r['config'])}"
                                        + (f" | {r['notes'][:80]}" if r["notes"] else "") + _tag_suffix(r["tags"])})
            if "task" in want:
                for r in conn.execute(
                    "SELECT id, title, status, lease_owner, tags, created_at FROM benchbook.tasks"
                    " WHERE project_id=%(p)s"
                    " AND (%(l)s::text IS NULL OR title ILIKE %(l)s) AND (%(s)s::text[] IS NULL OR status=ANY(%(s)s))"
                    " AND (cardinality(%(t)s::text[])=0 OR tags && %(t)s::text[])"
                    " AND (cardinality(%(a)s::text[])=0 OR tags @> %(a)s::text[])"
                    " ORDER BY created_at DESC LIMIT %(n)s",
                    {"p": self.project_id, "l": like, "s": statuses, "t": tg, "a": at, "n": limit}):
                    out.append({"id": short("task", r["id"]), "kind": "task", "at": r["created_at"],
                                "tags": list(r["tags"] or []),
                                "line": f"[{r['status']}] {r['title']}"
                                        + (f" ({r['lease_owner']})" if r["status"] == "claimed" else "")
                                        + _tag_suffix(r["tags"])})
        out.sort(key=lambda x: x["at"], reverse=True)
        return [{k: v for k, v in jsonable(o).items() if k != "at"} for o in out[:limit]]

    def sql(self, query: str) -> dict[str, Any]:
        """Read-only SQL over the per-project v_* views (orchestrator tool, §7.3)."""
        q = query.strip().rstrip(";").strip()
        if not q:
            raise BenchbookError("empty query")
        if ";" in q:
            raise BenchbookError("one statement only (no ';')")
        if not re.match(r"^(select|with|table|values)\b", q, re.IGNORECASE):
            raise BenchbookError("only SELECT queries over v_* views are allowed")
        if _FORBIDDEN_SQL.search(q):
            raise BenchbookError("query uses a forbidden function or command")
        conn, via_set_role = self._reader_conn()
        try:
            with conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                conn.execute("SET LOCAL statement_timeout = '2s'")
                conn.execute("SET LOCAL search_path = benchbook_q")
                # SET, not set_config(): migration 0006 revokes EXECUTE on set_config from the reader.
                conn.execute(psql.SQL("SET LOCAL benchbook.project = {}").format(psql.Literal(self.project_id)))
                if via_set_role:
                    conn.execute("SET LOCAL ROLE benchbook_reader")
                guard = conn.execute("SELECT current_user AS u, current_setting('benchbook.project') AS p").fetchone()
                try:
                    # Describe the original query without fetching any rows. Experiments can contain
                    # configurations larger than the entire SQL budget.
                    with conn.cursor(name="benchbook_columns") as columns:
                        columns.execute(q.encode("utf-8"))
                        cols = [c.name for c in (columns.description or [])]
                    bounded_query = psql.SQL(
                        "SELECT CASE WHEN octet_length(convert_to(row_data, 'UTF8')) <= {}"
                        " THEN row_data END AS row_data"
                        " FROM (SELECT row_to_json(benchbook_result.*)::text AS row_data"
                        " FROM (\n{}\n) AS benchbook_result) AS benchbook_serialized"
                    ).format(psql.Literal(SQL_TOKEN_LIMIT * 4), psql.SQL(q))
                    with conn.cursor(name="benchbook_rows", scrollable=False) as cursor:
                        cursor.execute(bounded_query)
                        fetched = cursor.fetchmany(SQL_ROW_LIMIT)
                        remaining = conn.execute(
                            psql.SQL("MOVE FORWARD ALL FROM {}").format(psql.Identifier(cursor.name))
                        ).rowcount
                    # Defence in depth (C4): if the query changed the project filter or the role, discard it.
                    after = conn.execute(
                        "SELECT current_user AS u, current_setting('benchbook.project') AS p").fetchone()
                    if after != guard:
                        raise BenchbookError("query changed the session's project or role; refused")
                except psycopg.errors.QueryCanceled as e:
                    raise BenchbookError("query exceeded the 2s statement timeout") from e
                except psycopg.errors.InsufficientPrivilege as e:
                    raise BenchbookError(
                        f"permission denied: only the v_* views are readable ({e.diag.message_primary})"
                    ) from e
                except psycopg.Error as e:
                    raise BenchbookError(f"SQL error: {e.diag.message_primary or e}") from e
        finally:
            conn.close()
        total = len(fetched) + remaining
        rows: list[dict[str, Any]] = []
        response: dict[str, Any] = {"columns": cols, "rows": rows, "row_count": total, "returned": 0,
                                    "truncated": total > 0}
        if estimate_tokens(json.dumps(response, ensure_ascii=False)) > SQL_TOKEN_LIMIT:
            raise BenchbookError("SQL column metadata exceeds the 4,000-token limit; select fewer columns")
        for row in fetched:
            if row["row_data"] is None:
                break
            rows.append(json.loads(row["row_data"]))
            response.update(returned=len(rows), truncated=len(rows) < total)
            if estimate_tokens(json.dumps(response, ensure_ascii=False)) > SQL_TOKEN_LIMIT:
                rows.pop()
                response.update(returned=len(rows), truncated=True)
                break
        return response

    def _reader_conn(self) -> tuple[psycopg.Connection[Any], bool]:
        """Connect as benchbook_reader so the session user itself is the reader. If that is impossible
        (a managed Postgres with password auth and no reader password), fall back to SET ROLE."""
        kw: dict[str, Any] = {"row_factory": dict_row, "autocommit": False, "user": "benchbook_reader"}
        if pw := localcfg.env("READER_PASSWORD"):
            kw["password"] = pw
        try:
            return psycopg.connect(self.url, **kw), False
        except psycopg.OperationalError as e:
            # SET ROLE keeps the owner as session user, so a query that escapes the reader role regains its
            # privileges. Only on explicit opt-in (C4).
            if localcfg.env("SQL_ALLOW_SET_ROLE") != "1":
                raise BenchbookError(
                    "benchbook_sql connects as the benchbook_reader role and could not log in "
                    f"({str(e).strip().splitlines()[0] if str(e).strip() else 'connection failed'}). Set a password "
                    "for it (ALTER ROLE benchbook_reader PASSWORD '...') and export BENCHBOOK_READER_PASSWORD, or set "
                    "BENCHBOOK_SQL_ALLOW_SET_ROLE=1 to accept the weaker SET ROLE fallback.") from e
            return psycopg.connect(self.url, row_factory=dict_row, autocommit=False), True

    def brief(self, task_id: str | UUID | None = None, budget_tokens: int = 2000,
              partition: str | None = None, tags: Sequence[str] | None = None, repo: Any = None,
              max_chars: int | None = None) -> str:
        """tags: only a pack brief that reads them (the code pack's, per module tag such as mod:media). repo and
        max_chars: the code pack's validity marks against that checkout's HEAD, and a character limit."""
        from .brief import compile_brief

        tid = self._rid(task_id, "task")
        return compile_brief(self, tid, budget_tokens, partition=partition, tags=tags, repo=repo, max_chars=max_chars)

    def export(self) -> Iterator[dict[str, Any]]:
        """The whole project as an append-only event stream, oldest first."""
        tables = ["agents", "tasks", "task_events", "sources", "experiments", "claims", "links", "decisions",
                  "dedup_hits", "brief_log", "settings_events", "blobs"]
        with self._conn() as conn:
            proj = conn.execute("SELECT * FROM benchbook.projects WHERE id=%s", (self.project_id,)).fetchone()
            yield {"type": "project", "record": jsonable(proj)}
            events: list[tuple[Any, str, dict[str, Any]]] = []
            for t in tables:
                # agents by column: token_hash is a credential check value and stays out of exports
                cols = psql.SQL("project_id, id, role, model, meta, created_at" if t == "agents" else "*")
                for r in conn.execute(psql.SQL("SELECT {} FROM benchbook.{} WHERE project_id=%s").format(
                        cols, psql.Identifier(t)), (self.project_id,)):
                    events.append((r["created_at"], t, r))
        events.sort(key=lambda e: (e[0], tables.index(e[1])))
        for _, t, r in events:
            plural = ("dedup_hits", "brief_log", "settings_events")
            yield {"type": t.rstrip("s") if t not in plural else t, "record": jsonable(r)}

    def sql_internal(self, query: str, params: Any = None) -> list[dict[str, Any]]:
        """Full-privilege read for adapters (viewer). Not exposed to agents."""
        with self._conn() as conn:
            return conn.execute(query, params).fetchall()  # type: ignore[no-any-return]


def _paired(runs: Sequence[dict[str, Any]], base: Sequence[dict[str, Any]], maximize: bool) -> dict[str, Any] | None:
    """Evidence and baseline runs of the same seed side by side (a per-seed mean when a seed ran more than once):
    how many seeds pair up, the mean difference (evidence - baseline) and on how many seeds the evidence is better.
    Kept in rerun_check for the reader; the verdict does not use it (DECISIONS.md, "Rerun rule")."""
    def by_seed(rows: Sequence[dict[str, Any]]) -> dict[int, float]:
        seeds: dict[int, list[float]] = {}
        for r in rows:
            if r["seed"] is not None and _num(r["primary_value"]) is not None:
                seeds.setdefault(int(r["seed"]), []).append(float(r["primary_value"]))
        return {s: _mean(v) for s, v in seeds.items()}

    ev, bs = by_seed(runs), by_seed(base)
    diffs = [ev[s] - bs[s] for s in sorted(set(ev) & set(bs))]
    if not diffs or not all(math.isfinite(d) for d in diffs):
        return None  # a difference past the float range (2e308): left out, as JSON cannot hold it
    better = sum(1 for d in diffs if (d > 0 if maximize else d < 0))
    return {"n": len(diffs), "mean_diff": _mean(diffs), "positive": better}


def _refusal(check: dict[str, Any], n_runs: int, min_seeds: int) -> str:
    """Why the reruns did not verify the claim, the point first: the autoresearch referee keeps the first 1000
    characters as an inconclusive decision's rationale."""
    base, n = check["baseline"], check.get("baseline_n")
    if ids := check.get("baseline_ids"):
        what = f"the runs this decision named ({', '.join(short('experiment', i) for i in ids)}, n={n})"
    elif check.get("baseline_id"):
        what = f"{check['baseline_source']}, n=1: {short('experiment', check['baseline_id'])}"
    else:
        what = str(check["baseline_source"]) + (f", n={n}" if n is not None else "")
    text = (f"verified needs the reruns to beat the baseline {base:.6g} ({what}) by epsilon {check['epsilon']:g}; "
            f"mean {check['mean']:.6g} over {n_runs} runs, independent reruns {check['rerun_mean']:.6g}. ")
    if ids:
        text += ("The claim does not reproduce against the runs it was compared with: decide inconclusive, or "
                 "refuted if beating them is what it claims.")
    else:
        text += ("This does not show the claim wrong. Keep it supported, or name the configuration the claim says it "
                 "beats with baseline_ids (CLI: decide --baseline e:...,e:...).")
    if isinstance(aside := check.get("set_aside"), dict):
        text += (f" Set aside: {short('experiment', aside['id'])} {aside['value']:.6g}, a better single run of a "
                 f"configuration with fewer than {min_seeds} seeds.")
    return text


def _rerun_check(detail: Any) -> Any:
    """A decision's oracle_detail.rerun_check. oracle_detail is whatever JSON the decider passed, not always an
    object."""
    return detail.get("rerun_check") if isinstance(detail, dict) else None


def baseline_text(check: Any) -> str | None:
    """What a rerun decision compared with, for get, the CLI and the viewer: 'e:…, e:… (mean …, n …)' for named
    runs, otherwise the value and where it came from."""
    if not isinstance(check, dict) or (base := _num(check.get("baseline"))) is None:
        return None
    n = f", n {n:g}" if (n := _num(check.get("baseline_n"))) is not None else ""
    if _ids(ids := check.get("baseline_ids")):
        return f"{', '.join(short('experiment', i) for i in ids)} (mean {base:.6g}{n})"
    source = check.get("baseline_source")
    text = f"{base:.6g} ({source if isinstance(source, str) else 'baseline'}{n})"
    aside = check.get("set_aside")
    if isinstance(aside, dict) and _ids([aside.get("id")]) and (value := _num(aside.get("value"))) is not None:
        text += f"; set aside {short('experiment', aside['id'])} {value:.6g} (fewer seeds)"
    return text


def _ids(v: Any) -> TypeGuard[list[str]]:
    """A non-empty list of record uuids, as the SDK writes them into rerun_check."""
    return isinstance(v, list) and bool(v) and all(isinstance(i, str) and _UUID_RE.match(i.lower()) for i in v)


def _mean(values: Iterable[float]) -> float:
    """The mean of finite values, for every rerun comparison (evidence, named and default baselines), so equal inputs
    give equal means: equal values are their own mean exactly, and values whose sum passes the float range (three of
    sys.float_info.max) are averaged scaled down by the largest magnitude instead."""
    xs = [float(x) for x in values]
    if all(x == xs[0] for x in xs):
        return xs[0]
    try:
        return fmean(xs)
    except OverflowError:
        scale = max(abs(x) for x in xs)
        return math.fsum(x / scale for x in xs) / len(xs) * scale


# Roles trusted to record a completion for someone else (check verify under a token, where the verifier cannot write
# in the reporter's name). A worker's payload.reported_by is a name it chose, not a report it relays.
RECORDS_FOR_OTHERS = ("orchestrator", "human", "harness")


def reporter_of(author: str, author_role: str | None, reported_by: Any) -> str:
    """Whose report a completion claim records, as far as the ledger can tell: payload.reported_by when the claim's
    author has a role that records for others, otherwise the author itself, whatever name it put in the payload."""
    if isinstance(reported_by, str) and reported_by and author_role in RECORDS_FOR_OTHERS:
        return reported_by
    return author


def implementers(author: str, author_role: str | None, reported_by: Any) -> set[str]:
    """Who did the work one completion claim reports; none of them can verify it (docs/code.md). The claim's author
    and the reporter named in payload.reported_by. The author is left out only when it recorded the claim for
    someone else: a lead, a person or a harness verifier naming a different reporter, which is what check verify
    does under a token, where it cannot write in the reporter's name. A worker that names someone else stays an
    implementer: naming another reporter can only add to the set. Ledger._completion adds, from every other
    completion of the same piece and commit, its reporter_of."""
    reporter = reported_by if isinstance(reported_by, str) and reported_by else None
    if reporter is not None and reporter != author and author_role in RECORDS_FOR_OTHERS:
        return {reporter}
    return {author} | ({reporter} if reporter is not None else set())


def attempt_summary(id: UUID, author: str, metrics: dict[str, Any]) -> dict[str, Any]:
    """One code attempt as the all_pass rule reads it. passed: every check it ran passed (checks_total > 0).
    complete: it ran every check declared at the merge-base (metrics.checks_declared, which check verify records);
    a run of some (--checks), or one that does not say what was declared, is partial and never verifies, though its
    failure still counts. The guard flags are kept as stored: only an explicit false counts as untouched."""
    total, passed = metrics.get("checks_total"), metrics.get("checks_passed")
    ok = (isinstance(total, int) and not isinstance(total, bool) and total > 0 and passed == total
          and isinstance(passed, int) and not isinstance(passed, bool))
    declared, ran = metrics.get("checks_declared"), metrics.get("checks")
    if isinstance(ran, dict):
        ok = ok and len(ran) == total and all(status == "ok" for status in ran.values())
    complete = (isinstance(declared, list) and bool(declared) and all(isinstance(n, str) for n in declared)
                and isinstance(ran, dict) and set(declared) <= set(ran))
    files = metrics.get("guard_files")
    guard_files = [f for f in files if isinstance(f, str)] if isinstance(files, list) else []
    # T04: what blocks a re-run is a weakened test, not any change to one. An attempt from before guard_weakened
    # existed is read as it was: every guarded change counts.
    weakened = metrics.get("guard_weakened")
    if isinstance(weakened, bool):
        wf = metrics.get("guard_weakened_files")
        weakened_files = [f for f in wf if isinstance(f, str)] if isinstance(wf, list) else []
    else:
        weakened, weakened_files = metrics.get("guard_touched"), guard_files
    return {"id": id, "author": author, "passed": ok, "complete": complete,
            # set on a run in the implementer's own checkout (check run, the Bash hook), whoever recorded it
            "via": metrics.get("via"),
            "guard_touched": metrics.get("guard_touched"), "checks_changed": metrics.get("checks_changed"),
            "guard_files": guard_files, "guard_weakened": weakened, "weakened_files": weakened_files}


def partition_text(v: Any) -> str | None:
    """The text Postgres `config ->> key` yields for a config value."""
    if v is None:
        return None
    if isinstance(v, str):
        return v
    return json.dumps(v, separators=(", ", ": ")) if isinstance(v, (dict, list)) else json.dumps(v)


def partition_epsilon(settings: dict[str, Any], part: str | None, default: float) -> float:
    p = (settings.get("partitions") or {}).get(part) if part is not None else None
    if isinstance(p, dict) and _num(p.get("epsilon")) is not None:
        return float(p["epsilon"])
    return float(default)


def merge_patch(target: Any, patch: Any) -> Any:
    """RFC 7386 JSON merge patch: objects merge recursively, null deletes, anything else replaces."""
    if not isinstance(patch, dict):
        return patch
    out = dict(target) if isinstance(target, dict) else {}
    for k, v in patch.items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = merge_patch(out.get(k), v)
    return out


def _tag_suffix(tags: Sequence[str] | None) -> str:
    return f" [tags: {', '.join(tags)}]" if tags else ""


def config_line(cfg: Any, max_len: int = 90) -> str:
    if not isinstance(cfg, dict):
        return str(cfg)[:max_len]
    parts = []
    for k in sorted(cfg):
        v = cfg[k]
        sv = json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, (dict, list)) else str(v)
        parts.append(f"{k}={sv}")
    s = ", ".join(parts)
    return s if len(s) <= max_len else s[: max_len - 1] + "…"


def schema_version_ok(url: str) -> bool:
    from ..db.migrate import current

    return current(url) == migrate_head()
