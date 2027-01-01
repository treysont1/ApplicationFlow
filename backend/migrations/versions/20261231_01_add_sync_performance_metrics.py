"""Persist privacy-safe Gmail sync performance metrics.

Revision ID: 20261231_01
Revises: 20261230_01
Create Date: 2026-12-31
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261231_01"
down_revision: Union[str, None] = "20261230_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sync_runs",
        sa.Column(
            "performance_metrics",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("sync_runs", "performance_metrics")
