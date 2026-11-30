"""Add decision oracle 'environment': an experiment invalidated because its environment spoiled the measurement.

Revision ID: 0010
Revises: 0009
"""
from benchbook.db.migrate import run_sql_file

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0010_environment_oracle.sql")


def downgrade() -> None:
    raise NotImplementedError("benchbook migrations are forward-only (append-only ledger, P1)")
