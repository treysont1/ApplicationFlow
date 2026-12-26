import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base

if TYPE_CHECKING:
    from app.models.application import Application
    from app.models.email import Email


class ApplicationEmailLink(Base):
    __tablename__ = "application_email_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["application_id", "user_id"],
            ["applications.id", "applications.user_id"],
            name="fk_application_email_links_application_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["email_id", "user_id"],
            ["emails.id", "emails.user_id"],
            name="fk_application_email_links_email_owner",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "link_origin IN ('classification', 'manual')",
            name="ck_application_email_links_origin",
        ),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
    )
    email_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    link_origin: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    application: Mapped["Application"] = relationship(back_populates="email_links")
    email: Mapped["Email"] = relationship(
        back_populates="application_links",
        overlaps="application,email_links",
    )
