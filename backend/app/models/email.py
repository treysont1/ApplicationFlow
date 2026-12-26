import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base

if TYPE_CHECKING:
    from app.models.application_email_link import ApplicationEmailLink
    from app.models.application_event import ApplicationEvent
    from app.models.email_classification import EmailClassification
    from app.models.oauth_account import OAuthAccount


class Email(Base):
    __tablename__ = "emails"
    __table_args__ = (
        UniqueConstraint(
            "oauth_account_id",
            "gmail_message_id",
            name="uq_emails_oauth_account_gmail_message",
        ),
        Index("uq_emails_id_user_id", "id", "user_id", unique=True),
        ForeignKeyConstraint(
            ["oauth_account_id", "user_id"],
            ["oauth_accounts.id", "oauth_accounts.user_id"],
            name="fk_emails_oauth_account_owner",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    oauth_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("oauth_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    gmail_message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    oauth_account: Mapped["OAuthAccount"] = relationship(
        back_populates="emails",
        foreign_keys=[oauth_account_id],
    )
    classification: Mapped["EmailClassification | None"] = relationship(
        back_populates="email",
        uselist=False,
    )
    application_links: Mapped[list["ApplicationEmailLink"]] = relationship(
        back_populates="email",
        overlaps="application,email_links",
    )
    application_events: Mapped[list["ApplicationEvent"]] = relationship(
        back_populates="email",
        overlaps="application,events",
    )
