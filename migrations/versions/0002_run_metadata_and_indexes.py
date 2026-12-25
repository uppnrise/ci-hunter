"""Add workflow metadata to workflow_runs and an index for per-workflow queries.

Revision ID: 0002_run_metadata_and_indexes
Revises: 0001_initial_schema
Create Date: 2026-12-25 00:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0002_run_metadata_and_indexes"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_workflow_runs_repo_workflow_run_number"


def upgrade() -> None:
    op.add_column("workflow_runs", sa.Column("workflow_id", sa.BigInteger(), nullable=True))
    op.add_column("workflow_runs", sa.Column("name", sa.Text(), nullable=True))
    op.add_column("workflow_runs", sa.Column("run_started_at", sa.Text(), nullable=True))
    op.create_index(
        INDEX_NAME,
        "workflow_runs",
        ["repo", "workflow_id", "run_number"],
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="workflow_runs")
    op.drop_column("workflow_runs", "run_started_at")
    op.drop_column("workflow_runs", "name")
    op.drop_column("workflow_runs", "workflow_id")
