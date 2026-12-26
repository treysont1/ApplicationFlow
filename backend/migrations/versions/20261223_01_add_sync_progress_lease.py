"""Track progress and fence recovered synchronization runs.

Revision ID: 20261223_01
Revises: 20261222_01
Create Date: 2026-12-23
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261223_01"
down_revision: Union[str, None] = "20261222_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sync_runs",
        sa.Column(
            "last_progress_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.execute(
        "UPDATE sync_runs SET last_progress_at = started_at"
    )
    with op.batch_alter_table("sync_runs") as batch_op:
        batch_op.alter_column(
            "last_progress_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        )
    op.add_column(
        "sync_runs",
        sa.Column(
            "run_generation",
            sa.Integer(),
            server_default="1",
            nullable=False,
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("sync_runs") as batch_op:
        batch_op.drop_column("run_generation")
        batch_op.drop_column("last_progress_at")
