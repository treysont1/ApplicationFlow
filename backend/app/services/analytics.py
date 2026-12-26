import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.analytics.aggregation import (
    AnalyticsApplication,
    AnalyticsEvent,
    AnalyticsFilters,
    aggregate_applications,
)
from app.models import Application


class AnalyticsService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get_analytics(
        self,
        user_id: uuid.UUID,
        filters: AnalyticsFilters,
    ) -> dict[str, object]:
        with self._session_factory() as db:
            applications = db.scalars(
                select(Application)
                .options(selectinload(Application.events))
                .where(Application.user_id == user_id)
                .order_by(Application.created_at, Application.id)
            ).all()
            records = [
                AnalyticsApplication(
                    id=application.id,
                    company_id=application.company_id,
                    is_incomplete=application.is_incomplete,
                    events=tuple(
                        AnalyticsEvent(
                            id=event.id,
                            event_type=event.event_type,
                            interview_round=event.interview_round,
                            occurred_at=event.occurred_at,
                            event_action=event.event_action,
                            supersedes_event_id=event.supersedes_event_id,
                        )
                        for event in application.events
                    ),
                )
                for application in applications
            ]
        return aggregate_applications(records, filters).to_dict()
