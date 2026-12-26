import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.aggregation import AnalyticsFilters
from app.database import Base
from app.models import Application, Company, User
from app.services.analytics import AnalyticsService


def test_analytics_service_only_loads_the_requested_users_applications() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine,
        class_=Session,
        expire_on_commit=False,
    )
    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    with session_factory.begin() as db:
        db.add_all(
            [
                User(
                    id=user_id,
                    google_subject="analytics-user",
                    verified_email="analytics@example.com",
                ),
                User(
                    id=other_user_id,
                    google_subject="other-analytics-user",
                    verified_email="other-analytics@example.com",
                ),
            ]
        )
        db.flush()
        own_company = Company(
            id=uuid.uuid4(),
            user_id=user_id,
            name="Own Company",
            normalized_name="own company",
        )
        other_company = Company(
            id=uuid.uuid4(),
            user_id=other_user_id,
            name="Other Company",
            normalized_name="other company",
        )
        db.add_all([own_company, other_company])
        db.flush()
        db.add_all(
            [
                Application(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    company_id=own_company.id,
                    role="Software Engineering Intern",
                    role_normalized="software engineering intern",
                    internship_period="Summer 2027",
                    internship_period_normalized="summer 2027",
                ),
                Application(
                    id=uuid.uuid4(),
                    user_id=other_user_id,
                    company_id=other_company.id,
                    role="Software Engineering Intern",
                    role_normalized="software engineering intern",
                    internship_period="Summer 2027",
                    internship_period_normalized="summer 2027",
                ),
            ]
        )

    result = AnalyticsService(session_factory).get_analytics(
        user_id,
        AnalyticsFilters(timezone=ZoneInfo("UTC")),
    )

    assert result["application_count"] == 1
    assert result["eventless_application_count"] == 1
    engine.dispose()
