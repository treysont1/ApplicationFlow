"""Keep superseding events within the same application and owner.

Revision ID: 20261226_01
Revises: 20261225_01
Create Date: 2026-12-26
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261226_01"
down_revision: Union[str, None] = "20261225_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("application_events") as batch_op:
        batch_op.create_unique_constraint(
            "uq_application_events_id_application_user",
            ["id", "application_id", "user_id"],
        )
        batch_op.create_foreign_key(
            "fk_application_events_supersedes_owner",
            "application_events",
            ["supersedes_event_id", "application_id", "user_id"],
            ["id", "application_id", "user_id"],
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    with op.batch_alter_table("application_events") as batch_op:
        batch_op.drop_constraint(
            "fk_application_events_supersedes_owner",
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            "uq_application_events_id_application_user",
            type_="unique",
        )
