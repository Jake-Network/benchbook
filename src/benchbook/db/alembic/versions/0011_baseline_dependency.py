"""A verified rerun decision whose baseline runs were invalidated is flagged evidence_invalidated.

Revision ID: 0011
Revises: 0010
"""
from benchbook.db.migrate import run_sql_file

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0011_baseline_dependency.sql")


def downgrade() -> None:
    raise NotImplementedError("benchbook migrations are forward-only (append-only ledger, P1)")
