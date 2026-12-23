"""Add OAuth accounts and minimal Gmail synchronization tables.

Revision ID: 20261222_01
Revises:
Create Date: 2026-12-22
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261222_01"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("google_subject", sa.String(length=255), nullable=False),
        sa.Column("verified_email", sa.String(length=320), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("google_subject", name="uq_users_google_subject"),
    )
    op.create_table(
        "oauth_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("gmail_email", sa.String(length=320), nullable=False),
        sa.Column("granted_scopes", sa.JSON(), nullable=False),
        sa.Column("encrypted_access_token", sa.LargeBinary(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.LargeBinary(), nullable=True),
        sa.Column("access_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "connection_status",
            sa.String(length=32),
            server_default="connected",
            nullable=False,
        ),
        sa.Column("last_successful_sync_at", sa.DateTime(timezone=True), nullable=True),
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
            "connection_status IN ('connected', 'reauthorization_required')",
            name="ck_oauth_accounts_connection_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_oauth_accounts_user_id"),
    )
    op.create_table(
        "emails",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("oauth_account_id", sa.Uuid(), nullable=False),
        sa.Column("gmail_message_id", sa.String(length=255), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["oauth_account_id"], ["oauth_accounts.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "oauth_account_id",
            "gmail_message_id",
            name="uq_emails_oauth_account_gmail_message",
        ),
    )
    op.create_table(
        "sync_runs",
        sa.Column("oauth_account_id", sa.Uuid(), nullable=False),
        sa.Column("requested_start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("requested_end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pages_processed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages_found", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages_inserted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages_duplicate", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages_skipped", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages_failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_categories", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'failed')",
            name="ck_sync_runs_status",
        ),
        sa.CheckConstraint(
            "requested_start_at < requested_end_at",
            name="ck_sync_runs_requested_range",
        ),
        sa.CheckConstraint(
            "pages_processed >= 0 AND messages_found >= 0 AND messages_inserted >= 0 "
            "AND messages_duplicate >= 0 AND messages_skipped >= 0 AND messages_failed >= 0",
            name="ck_sync_runs_nonnegative_counts",
        ),
        sa.ForeignKeyConstraint(
            ["oauth_account_id"], ["oauth_accounts.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("oauth_account_id"),
    )


def downgrade() -> None:
    op.drop_table("sync_runs")
    op.drop_table("emails")
    op.drop_table("oauth_accounts")
    op.drop_table("users")
