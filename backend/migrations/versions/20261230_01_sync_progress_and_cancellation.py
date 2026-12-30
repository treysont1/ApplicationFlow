"""Track date-window coverage and cooperative sync cancellation.

Revision ID: 20261230_01
Revises: 20261226_01
Create Date: 2026-12-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_01"
down_revision: Union[str, None] = "20261226_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sync_runs",
        sa.Column("phase", sa.String(length=24), server_default="metadata", nullable=False),
    )
    op.add_column(
        "sync_runs",
        sa.Column("metadata_covered_through_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sync_runs",
        sa.Column("classification_covered_through_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sync_runs",
        sa.Column("current_window_start_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sync_runs",
        sa.Column("current_window_end_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sync_runs",
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.execute(
        "UPDATE sync_runs SET "
        "metadata_covered_through_at = CASE "
        "WHEN status = 'completed' THEN requested_end_at "
        "ELSE requested_start_at END, "
        "phase = CASE WHEN status = 'completed' THEN 'completed' "
        "ELSE 'metadata' END"
    )
    with op.batch_alter_table("sync_runs") as batch_op:
        batch_op.drop_constraint("ck_sync_runs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_sync_runs_status",
            "status IN ('running', 'completed', 'partial', 'failed', 'cancelled')",
        )
        batch_op.create_check_constraint(
            "ck_sync_runs_phase",
            "phase IN ('metadata', 'classification', 'completed')",
        )


def downgrade() -> None:
    op.execute(
        "UPDATE sync_runs SET status = 'failed' WHERE status = 'cancelled'"
    )
    with op.batch_alter_table("sync_runs") as batch_op:
        batch_op.drop_constraint("ck_sync_runs_phase", type_="check")
        batch_op.drop_constraint("ck_sync_runs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_sync_runs_status",
            "status IN ('running', 'completed', 'partial', 'failed')",
        )
        batch_op.drop_column("cancel_requested")
        batch_op.drop_column("current_window_end_at")
        batch_op.drop_column("current_window_start_at")
        batch_op.drop_column("classification_covered_through_at")
        batch_op.drop_column("metadata_covered_through_at")
        batch_op.drop_column("phase")
