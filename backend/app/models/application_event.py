import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base
from app.domain.application_events import EVENT_TYPES

if TYPE_CHECKING:
    from app.models.application import Application
    from app.models.email import Email
    from app.models.email_classification import EmailClassification


class ApplicationEvent(Base):
    __tablename__ = "application_events"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "application_id",
            "user_id",
            name="uq_application_events_id_application_user",
        ),
        ForeignKeyConstraint(
            ["application_id", "user_id"],
            ["applications.id", "applications.user_id"],
            name="fk_application_events_application_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["email_id", "user_id"],
            ["emails.id", "emails.user_id"],
            name="fk_application_events_email_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["supersedes_event_id", "application_id", "user_id"],
            [
                "application_events.id",
                "application_events.application_id",
                "application_events.user_id",
            ],
            name="fk_application_events_supersedes_owner",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_action IN ('record', 'retract')",
            name="ck_application_events_action",
        ),
        CheckConstraint(
            "origin IN ('classification', 'manual')",
            name="ck_application_events_origin",
        ),
        CheckConstraint(
            "(event_action = 'record' AND event_type IS NOT NULL AND event_type IN "
            f"({', '.join(repr(event_type) for event_type in EVENT_TYPES)}) "
            "AND occurred_at IS NOT NULL AND "
            "((event_type = 'interview' AND interview_round IS NOT NULL "
            "AND interview_round > 0) OR "
            "(event_type <> 'interview' AND interview_round IS NULL))) OR "
            "(event_action = 'retract' AND event_type IS NULL "
            "AND interview_round IS NULL AND occurred_at IS NULL "
            "AND supersedes_event_id IS NOT NULL)",
            name="ck_application_events_event_shape",
        ),
        Index("ix_application_events_application_time", "application_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    email_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )
    classification_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("email_classifications.id", ondelete="RESTRICT"),
    )
    event_type: Mapped[str | None] = mapped_column(String(32))
    interview_round: Mapped[int | None] = mapped_column(Integer)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    event_action: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="record",
        server_default="record",
    )
    origin: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="classification",
        server_default="classification",
    )
    supersedes_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("application_events.id", ondelete="RESTRICT"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    application: Mapped["Application"] = relationship(back_populates="events")
    email: Mapped["Email | None"] = relationship(
        back_populates="application_events",
        overlaps="application,events",
    )
    classification: Mapped["EmailClassification | None"] = relationship(
        back_populates="application_events"
    )
    supersedes: Mapped["ApplicationEvent | None"] = relationship(
        remote_side="ApplicationEvent.id",
        foreign_keys=[supersedes_event_id],
    )
