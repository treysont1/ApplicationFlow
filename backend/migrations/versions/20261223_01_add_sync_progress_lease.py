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
            server_default=sa.func.now(),
            nullable=True,
        ),
    )
    op.execute(
        "UPDATE sync_runs SET last_progress_at = started_at"
    )
    op.alter_column(
        "sync_runs",
        "last_progress_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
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
    op.drop_column("sync_runs", "run_generation")
    op.drop_column("sync_runs", "last_progress_at")
