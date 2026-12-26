import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    JSON,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base

if TYPE_CHECKING:
    from app.models.email import Email
    from app.models.sync_run import SyncRun
    from app.models.user import User


class OAuthAccount(Base):
    __tablename__ = "oauth_accounts"
    __table_args__ = (
        CheckConstraint(
            "connection_status IN ('connected', 'reauthorization_required')",
            name="ck_oauth_accounts_connection_status",
        ),
        UniqueConstraint("user_id", name="uq_oauth_accounts_user_id"),
        Index(
            "uq_oauth_accounts_id_user_id",
            "id",
            "user_id",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    gmail_email: Mapped[str] = mapped_column(String(320), nullable=False)
    granted_scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    encrypted_access_token: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    encrypted_refresh_token: Mapped[bytes | None] = mapped_column(LargeBinary)
    access_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connection_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="connected", server_default="connected"
    )
    last_successful_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="oauth_account")
    emails: Mapped[list["Email"]] = relationship(
        back_populates="oauth_account",
        foreign_keys="Email.oauth_account_id",
    )
    sync_run: Mapped["SyncRun | None"] = relationship(back_populates="oauth_account", uselist=False)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id) if self.id is not None else None,
            "gmail_email": self.gmail_email,
            "granted_scopes": list(self.granted_scopes),
            "connection_status": self.connection_status,
            "last_successful_sync_at": (
                self.last_successful_sync_at.isoformat()
                if self.last_successful_sync_at is not None
                else None
            ),
        }
