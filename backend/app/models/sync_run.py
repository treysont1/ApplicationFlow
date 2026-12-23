import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base

if TYPE_CHECKING:
    from app.models.oauth_account import OAuthAccount


class SyncRun(Base):
    __tablename__ = "sync_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'failed')",
            name="ck_sync_runs_status",
        ),
        CheckConstraint(
            "requested_start_at < requested_end_at",
            name="ck_sync_runs_requested_range",
        ),
        CheckConstraint(
            "pages_processed >= 0 AND messages_found >= 0 AND messages_inserted >= 0 "
            "AND messages_duplicate >= 0 AND messages_skipped >= 0 AND messages_failed >= 0",
            name="ck_sync_runs_nonnegative_counts",
        ),
    )

    oauth_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("oauth_accounts.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    requested_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requested_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pages_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    messages_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    messages_inserted: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    messages_duplicate: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    messages_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    messages_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_categories: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    oauth_account: Mapped["OAuthAccount"] = relationship(back_populates="sync_run")
