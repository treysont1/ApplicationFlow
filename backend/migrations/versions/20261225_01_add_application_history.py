"""Add applications, email associations, and recruiting event history.

Revision ID: 20261225_01
Revises: 20261224_01
Create Date: 2026-12-25
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261225_01"
down_revision: Union[str, None] = "20261224_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_oauth_accounts_id_user_id",
        "oauth_accounts",
        ["id", "user_id"],
        unique=True,
    )
    op.add_column("emails", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.execute(
        sa.text(
            "UPDATE emails SET user_id = ("
            "SELECT oauth_accounts.user_id FROM oauth_accounts "
            "WHERE oauth_accounts.id = emails.oauth_account_id)"
        )
    )
    with op.batch_alter_table("emails") as batch_op:
        batch_op.alter_column(
            "user_id",
            existing_type=sa.Uuid(),
            nullable=False,
        )
        batch_op.create_foreign_key(
            "fk_emails_oauth_account_owner",
            "oauth_accounts",
            ["oauth_account_id", "user_id"],
            ["id", "user_id"],
            ondelete="RESTRICT",
        )
    op.create_index(
        "uq_emails_id_user_id",
        "emails",
        ["id", "user_id"],
        unique=True,
    )
    op.create_table(
        "companies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("normalized_name", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_companies_user_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "id",
            "user_id",
            name="uq_companies_id_user_id",
        ),
        sa.UniqueConstraint(
            "user_id",
            "normalized_name",
            name="uq_companies_user_normalized_name",
        ),
    )
    op.create_table(
        "applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=255), nullable=True),
        sa.Column("role_normalized", sa.String(length=255), nullable=True),
        sa.Column("internship_period", sa.String(length=120), nullable=True),
        sa.Column(
            "internship_period_normalized",
            sa.String(length=120),
            nullable=True,
        ),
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
            "(role IS NULL AND role_normalized IS NULL) OR "
            "(role IS NOT NULL AND role_normalized IS NOT NULL)",
            name="ck_applications_role_normalization",
        ),
        sa.CheckConstraint(
            "(internship_period IS NULL AND internship_period_normalized IS NULL) OR "
            "(internship_period IS NOT NULL AND internship_period_normalized IS NOT NULL)",
            name="ck_applications_period_normalization",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_applications_user_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "user_id"],
            ["companies.id", "companies.user_id"],
            name="fk_applications_company_owner",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "id",
            "user_id",
            name="uq_applications_id_user_id",
        ),
    )
    op.create_index(
        "ix_applications_user_id",
        "applications",
        ["user_id"],
    )
    op.create_index(
        "uq_applications_complete_identity",
        "applications",
        ["user_id", "company_id", "role_normalized", "internship_period_normalized"],
        unique=True,
        postgresql_where=sa.text(
            "role_normalized IS NOT NULL "
            "AND internship_period_normalized IS NOT NULL"
        ),
        sqlite_where=sa.text(
            "role_normalized IS NOT NULL "
            "AND internship_period_normalized IS NOT NULL"
        ),
    )
    op.create_table(
        "application_email_links",
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("email_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("link_origin", sa.String(length=24), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "link_origin IN ('classification', 'manual')",
            name="ck_application_email_links_origin",
        ),
        sa.ForeignKeyConstraint(
            ["application_id", "user_id"],
            ["applications.id", "applications.user_id"],
            name="fk_application_email_links_application_owner",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["email_id", "user_id"],
            ["emails.id", "emails.user_id"],
            name="fk_application_email_links_email_owner",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("application_id", "email_id"),
    )
    op.create_index(
        "ix_application_email_links_email_id",
        "application_email_links",
        ["email_id"],
    )
    op.create_table(
        "application_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("email_id", sa.Uuid(), nullable=True),
        sa.Column("classification_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=True),
        sa.Column("interview_round", sa.Integer(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "event_action",
            sa.String(length=16),
            server_default="record",
            nullable=False,
        ),
        sa.Column(
            "origin",
            sa.String(length=24),
            server_default="classification",
            nullable=False,
        ),
        sa.Column("supersedes_event_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_action IN ('record', 'retract')",
            name="ck_application_events_action",
        ),
        sa.CheckConstraint(
            "origin IN ('classification', 'manual')",
            name="ck_application_events_origin",
        ),
        sa.CheckConstraint(
            "(event_action = 'record' AND event_type IS NOT NULL AND event_type IN "
            "('application_received', 'under_review', 'online_assessment', "
            "'interview', 'rejected', 'offer', 'withdrawn') "
            "AND occurred_at IS NOT NULL AND "
            "((event_type = 'interview' AND interview_round IS NOT NULL "
            "AND interview_round > 0) OR "
            "(event_type <> 'interview' AND interview_round IS NULL))) OR "
            "(event_action = 'retract' AND event_type IS NULL "
            "AND interview_round IS NULL AND occurred_at IS NULL "
            "AND supersedes_event_id IS NOT NULL)",
            name="ck_application_events_event_shape",
        ),
        sa.ForeignKeyConstraint(
            ["application_id", "user_id"],
            ["applications.id", "applications.user_id"],
            name="fk_application_events_application_owner",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["email_id", "user_id"],
            ["emails.id", "emails.user_id"],
            name="fk_application_events_email_owner",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["classification_id"],
            ["email_classifications.id"],
            name="fk_application_events_classification_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_event_id"],
            ["application_events.id"],
            name="fk_application_events_supersedes",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_application_events_application_time",
        "application_events",
        ["application_id", "occurred_at"],
    )


def downgrade() -> None:
    op.drop_table("application_events")
    op.drop_index(
        "ix_application_email_links_email_id",
        table_name="application_email_links",
    )
    op.drop_table("application_email_links")
    op.drop_index(
        "uq_applications_complete_identity",
        table_name="applications",
    )
    op.drop_index("ix_applications_user_id", table_name="applications")
    op.drop_table("applications")
    op.drop_table("companies")
    op.drop_index("uq_emails_id_user_id", table_name="emails")
    with op.batch_alter_table("emails") as batch_op:
        batch_op.drop_constraint("fk_emails_oauth_account_owner", type_="foreignkey")
        batch_op.drop_column("user_id")
    op.drop_index("uq_oauth_accounts_id_user_id", table_name="oauth_accounts")
