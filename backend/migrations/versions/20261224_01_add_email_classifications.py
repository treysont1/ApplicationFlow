"""Add per-email classification and correction records.

Revision ID: 20261224_01
Revises: 20261223_01
Create Date: 2026-12-24
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261224_01"
down_revision: Union[str, None] = "20261223_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "email_classifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email_id", sa.Uuid(), nullable=False),
        sa.Column("ai_result", sa.JSON(), nullable=True),
        sa.Column("human_correction", sa.JSON(), nullable=True),
        sa.Column("review_status", sa.String(length=24), nullable=False),
        sa.Column("review_reasons", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "review_status IN ('accepted', 'review_required', 'corrected')",
            name="ck_email_classifications_review_status",
        ),
        sa.CheckConstraint(
            "(review_status = 'accepted' AND ai_result IS NOT NULL "
            "AND human_correction IS NULL) OR "
            "(review_status = 'review_required' AND human_correction IS NULL) OR "
            "(review_status = 'corrected' AND human_correction IS NOT NULL)",
            name="ck_email_classifications_result_state",
        ),
        sa.ForeignKeyConstraint(["email_id"], ["emails.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email_id", name="uq_email_classifications_email_id"),
    )


def downgrade() -> None:
    op.drop_table("email_classifications")
