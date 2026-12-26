import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    JSON,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base

if TYPE_CHECKING:
    from app.models.application_event import ApplicationEvent
    from app.models.email import Email


class EmailClassification(Base):
    __tablename__ = "email_classifications"
    __table_args__ = (
        UniqueConstraint("email_id", name="uq_email_classifications_email_id"),
        CheckConstraint(
            "review_status IN ('accepted', 'review_required', 'corrected')",
            name="ck_email_classifications_review_status",
        ),
        CheckConstraint(
            "(review_status = 'accepted' AND ai_result IS NOT NULL "
            "AND human_correction IS NULL) OR "
            "(review_status = 'review_required' AND human_correction IS NULL) OR "
            "(review_status = 'corrected' AND human_correction IS NOT NULL)",
            name="ck_email_classifications_result_state",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    email_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("emails.id", ondelete="RESTRICT"),
        nullable=False,
    )
    ai_result: Mapped[dict[str, object] | None] = mapped_column(
        JSON(none_as_null=True),
        nullable=True,
    )
    human_correction: Mapped[dict[str, object] | None] = mapped_column(
        JSON(none_as_null=True),
        nullable=True,
    )
    review_status: Mapped[str] = mapped_column(String(24), nullable=False)
    review_reasons: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    email: Mapped["Email"] = relationship(back_populates="classification")
    application_events: Mapped[list["ApplicationEvent"]] = relationship(
        back_populates="classification",
    )
