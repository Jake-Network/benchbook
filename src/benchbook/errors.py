"""Exceptions raised by the SDK. Adapters (CLI, MCP, hooks) map these to user-facing errors."""
from __future__ import annotations

from typing import Any


class BenchbookError(Exception):
    """A user error: bad input, unknown id, forbidden action. CLI exit code 1."""


class ValidationFailed(BenchbookError):
    """Input failed schema validation (P3). `problems` holds one line per violation."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("validation failed:\n" + "\n".join(f"- {p}" for p in problems))


class NotFound(BenchbookError):
    pass


class Ambiguous(BenchbookError):
    pass


class PermissionDenied(BenchbookError):
    pass


class InvalidAgentToken(PermissionDenied):
    """The database rejected this token for the requested project."""


class LeaseLost(BenchbookError):
    """message says which case it is (Ledger._lease_lost): the lease ran out with nobody taking the task, another
    agent took it over, or the task is finished."""

    def __init__(self, task_id: str, message: str | None = None):
        self.task_id = task_id
        super().__init__(message or (
            f"lease lost on task {task_id}: another agent holds it or it is finished. "
            "Do not discard results: record experiments without task_id."
        ))


class InvalidTransition(BenchbookError):
    """check: when a `verified` by oracle rerun is refused for not beating its baseline, the rerun_check the decision
    would have stored (means, baseline, epsilon), so the lead can keep the numbers with the decision it records
    instead (`inconclusive`, oracle_detail.rerun_check)."""

    def __init__(self, message: str, check: dict[str, Any] | None = None):
        self.check = check
        super().__init__(message)


class Conflict(BenchbookError):
    """Someone else is already doing this (a live intent with the same key). CLI exit code 2."""

    def __init__(self, message: str, existing: object = None, agent: str | None = None):
        self.existing = existing
        self.agent = agent
        super().__init__(message)
