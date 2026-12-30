import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    false,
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
            "status IN ('running', 'completed', 'partial', 'failed', 'cancelled')",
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
        CheckConstraint(
            "phase IN ('metadata', 'classification', 'completed')",
            name="ck_sync_runs_phase",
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
    last_progress_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    phase: Mapped[str] = mapped_column(
        String(24), nullable=False, default="metadata", server_default="metadata"
    )
    metadata_covered_through_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    classification_covered_through_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    current_window_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    current_window_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    cancel_requested: Mapped[bool] = mapped_column(
        default=False, server_default=false(), nullable=False
    )
    run_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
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

    def to_public_dict(self) -> dict[str, object]:
        def utc_isoformat(value: datetime) -> str:
            if value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            return value.astimezone(UTC).isoformat()

        return {
            "requested_start_at": utc_isoformat(self.requested_start_at),
            "requested_end_at": utc_isoformat(self.requested_end_at),
            "status": self.status,
            "started_at": utc_isoformat(self.started_at),
            "last_progress_at": utc_isoformat(self.last_progress_at),
            "phase": self.phase,
            "metadata_covered_through_at": (
                utc_isoformat(self.metadata_covered_through_at)
                if self.metadata_covered_through_at is not None
                else None
            ),
            "classification_covered_through_at": (
                utc_isoformat(self.classification_covered_through_at)
                if self.classification_covered_through_at is not None
                else None
            ),
            "current_window_start_at": (
                utc_isoformat(self.current_window_start_at)
                if self.current_window_start_at is not None
                else None
            ),
            "current_window_end_at": (
                utc_isoformat(self.current_window_end_at)
                if self.current_window_end_at is not None
                else None
            ),
            "cancel_requested": self.cancel_requested,
            "finished_at": (
                utc_isoformat(self.finished_at)
                if self.finished_at is not None
                else None
            ),
            "pages_processed": self.pages_processed,
            "messages_found": self.messages_found,
            "messages_inserted": self.messages_inserted,
            "messages_duplicate": self.messages_duplicate,
            "messages_skipped": self.messages_skipped,
            "messages_failed": self.messages_failed,
            "error_categories": list(self.error_categories),
        }
