import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database import Base

if TYPE_CHECKING:
    from app.models.application_email_link import ApplicationEmailLink
    from app.models.application_event import ApplicationEvent
    from app.models.company import Company


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["company_id", "user_id"],
            ["companies.id", "companies.user_id"],
            name="fk_applications_company_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_applications_user_id",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "user_id", name="uq_applications_id_user_id"),
        CheckConstraint(
            "(role IS NULL AND role_normalized IS NULL) OR "
            "(role IS NOT NULL AND role_normalized IS NOT NULL)",
            name="ck_applications_role_normalization",
        ),
        CheckConstraint(
            "(internship_period IS NULL AND internship_period_normalized IS NULL) OR "
            "(internship_period IS NOT NULL AND internship_period_normalized IS NOT NULL)",
            name="ck_applications_period_normalization",
        ),
        Index(
            "uq_applications_complete_identity",
            "user_id",
            "company_id",
            "role_normalized",
            "internship_period_normalized",
            unique=True,
            postgresql_where=text(
                "role_normalized IS NOT NULL "
                "AND internship_period_normalized IS NOT NULL"
            ),
            sqlite_where=text(
                "role_normalized IS NOT NULL "
                "AND internship_period_normalized IS NOT NULL"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    role: Mapped[str | None] = mapped_column(String(255))
    role_normalized: Mapped[str | None] = mapped_column(String(255))
    internship_period: Mapped[str | None] = mapped_column(String(120))
    internship_period_normalized: Mapped[str | None] = mapped_column(String(120))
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

    company: Mapped["Company"] = relationship(back_populates="applications")
    email_links: Mapped[list["ApplicationEmailLink"]] = relationship(
        back_populates="application",
        passive_deletes="all",
    )
    events: Mapped[list["ApplicationEvent"]] = relationship(
        back_populates="application",
        passive_deletes="all",
    )

    @property
    def is_incomplete(self) -> bool:
        return self.role is None or self.internship_period is None
