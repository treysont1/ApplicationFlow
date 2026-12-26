from collections.abc import Iterator
from datetime import UTC, datetime
import uuid

import pytest
from flask.testing import FlaskClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app import create_app
from app.database import Base, create_session_factory
from app.models import Application, ApplicationEvent, Company, User


@pytest.fixture
def analytics_api_context() -> Iterator[
    tuple[FlaskClient, sessionmaker[Session], uuid.UUID, uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    company_id = uuid.uuid4()
    other_company_id = uuid.uuid4()
    application_ids = {
        "offer": uuid.uuid4(),
        "rejected": uuid.uuid4(),
        "incomplete": uuid.uuid4(),
        "eventless": uuid.uuid4(),
        "foreign": uuid.uuid4(),
    }
    app = create_app()
    app.config.update(TESTING=True, SECRET_KEY="analytics-api-test-secret")
    app.extensions["db_session_factory"] = session_factory

    with session_factory.begin() as db:
        db.add_all(
            [
                User(
                    id=user_id,
                    google_subject="analytics-api-user",
                    verified_email="analytics@example.com",
                ),
                User(
                    id=other_user_id,
                    google_subject="other-analytics-api-user",
                    verified_email="other-analytics@example.com",
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                Company(
                    id=company_id,
                    user_id=user_id,
                    name="Example Corp",
                    normalized_name="example corp",
                ),
                Company(
                    id=other_company_id,
                    user_id=other_user_id,
                    name="Other Corp",
                    normalized_name="other corp",
                ),
            ]
        )
        db.flush()
        applications = [
            Application(
                id=application_ids["offer"],
                user_id=user_id,
                company_id=company_id,
                role="Software Engineering Intern",
                role_normalized="software engineering intern",
                internship_period="Summer 2027",
                internship_period_normalized="summer 2027",
            ),
            Application(
                id=application_ids["rejected"],
                user_id=user_id,
                company_id=company_id,
                role="Data Engineering Intern",
                role_normalized="data engineering intern",
                internship_period="Summer 2027",
                internship_period_normalized="summer 2027",
            ),
            Application(
                id=application_ids["incomplete"],
                user_id=user_id,
                company_id=company_id,
                role=None,
                role_normalized=None,
                internship_period=None,
                internship_period_normalized=None,
            ),
            Application(
                id=application_ids["eventless"],
                user_id=user_id,
                company_id=company_id,
                role="Product Intern",
                role_normalized="product intern",
                internship_period="Summer 2027",
                internship_period_normalized="summer 2027",
            ),
            Application(
                id=application_ids["foreign"],
                user_id=other_user_id,
                company_id=other_company_id,
                role="Software Engineering Intern",
                role_normalized="software engineering intern",
                internship_period="Summer 2027",
                internship_period_normalized="summer 2027",
            ),
        ]
        db.add_all(applications)
        db.flush()

        event_rows = [
            (
                "offer",
                "application_received",
                datetime(2026, 12, 1, 12, tzinfo=UTC),
                None,
                "record",
                None,
            ),
            (
                "offer",
                "interview",
                datetime(2026, 12, 2, 12, tzinfo=UTC),
                1,
                "record",
                None,
            ),
            (
                "offer",
                "offer",
                datetime(2026, 12, 3, 12, tzinfo=UTC),
                None,
                "record",
                None,
            ),
            (
                "rejected",
                "application_received",
                datetime(2026, 12, 1, 13, tzinfo=UTC),
                None,
                "record",
                None,
            ),
            (
                "rejected",
                "rejected",
                datetime(2026, 12, 4, 12, tzinfo=UTC),
                None,
                "record",
                None,
            ),
            (
                "incomplete",
                "application_received",
                datetime(2026, 12, 1, 14, tzinfo=UTC),
                None,
                "record",
                None,
            ),
            (
                "eventless",
                "application_received",
                datetime(2026, 12, 1, 15, tzinfo=UTC),
                None,
                "record",
                None,
            ),
            (
                "foreign",
                "application_received",
                datetime(2026, 12, 1, 16, tzinfo=UTC),
                None,
                "record",
                None,
            ),
        ]
        event_ids: dict[str, uuid.UUID] = {}
        for name, event_type, occurred_at, interview_round, action, supersedes_id in (
            event_rows
        ):
            event_id = uuid.uuid4()
            event_ids[f"{name}:{event_type}"] = event_id
            owner_id = other_user_id if name == "foreign" else user_id
            db.add(
                ApplicationEvent(
                    id=event_id,
                    application_id=application_ids[name],
                    user_id=owner_id,
                    event_type=event_type,
                    occurred_at=occurred_at,
                    interview_round=interview_round,
                    event_action=action,
                    supersedes_event_id=supersedes_id,
                )
            )
        db.flush()
        db.add(
            ApplicationEvent(
                id=uuid.uuid4(),
                application_id=application_ids["eventless"],
                user_id=user_id,
                event_type=None,
                occurred_at=None,
                interview_round=None,
                event_action="retract",
                supersedes_event_id=event_ids[
                    "eventless:application_received"
                ],
            )
        )

    with app.test_client() as client:
        yield client, session_factory, user_id, company_id
    engine.dispose()


def _sign_in(client: FlaskClient, user_id: uuid.UUID) -> None:
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)


def test_analytics_requires_authentication_and_disables_caching(
    analytics_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, _, _ = analytics_api_context

    response = client.get("/api/analytics")

    assert response.status_code == 401
    assert response.json["error"] == "authentication_required"
    assert response.headers["Cache-Control"] == "no-store"


def test_analytics_returns_owner_scoped_metrics_and_honors_independent_options(
    analytics_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, _ = analytics_api_context
    _sign_in(client, user_id)

    response = client.get("/api/analytics")
    metrics_only = client.get("/api/analytics?include_eventless_in_metrics=true")
    sankey_only = client.get("/api/analytics?include_eventless_in_sankey=true")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["analytics"]["application_count"] == 4
    assert response.json["analytics"]["eventless_application_count"] == 1
    assert response.json["analytics"]["metrics"]["application_to_interview"][
        "denominator"
    ] == 2
    assert sum(
        path["application_count"]
        for path in response.json["analytics"]["sankey_paths"]
    ) == 3

    assert metrics_only.json["analytics"]["metrics"]["application_to_interview"][
        "denominator"
    ] == 3
    assert sum(
        path["application_count"]
        for path in metrics_only.json["analytics"]["sankey_paths"]
    ) == 3

    assert sankey_only.json["analytics"]["metrics"]["application_to_interview"][
        "denominator"
    ] == 2
    eventless_path = next(
        path
        for path in sankey_only.json["analytics"]["sankey_paths"]
        if path["no_active_event_count"] == 1
    )
    assert eventless_path["stages"] == ["application_received"]


def test_analytics_combines_company_status_and_local_date_filters(
    analytics_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, company_id = analytics_api_context
    _sign_in(client, user_id)

    response = client.get(
        "/api/analytics",
        query_string={
            "company_id": str(company_id),
            "current_status": "offer",
            "start_date": "2026-12-01",
            "end_date": "2026-12-01",
            "timezone": "America/Los_Angeles",
        },
    )

    assert response.status_code == 200
    analytics = response.json["analytics"]
    assert analytics["application_count"] == 1
    assert analytics["metrics"]["application_to_offer"] == {
        "numerator": 1,
        "denominator": 1,
        "rate": 1.0,
    }


@pytest.mark.parametrize(
    "query_string",
    [
        "start_date=2026-1-1&timezone=UTC",
        "start_date=2026-12-02",
        "start_date=2026-12-02&end_date=2026-12-01&timezone=UTC",
        "start_date=0001-01-01&timezone=Etc/GMT-14",
        "timezone=Not/A_Timezone",
        "timezone=",
        "start_date=2026-12-02&timezone=",
        "company_id=not-a-uuid",
        "current_status=ghosted",
        "include_eventless_in_sankey=yes",
        "unexpected=value",
        "current_status=offer&current_status=rejected",
    ],
)
def test_analytics_rejects_invalid_or_ambiguous_filters(
    analytics_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
    query_string: str,
) -> None:
    client, _, user_id, _ = analytics_api_context
    _sign_in(client, user_id)

    response = client.get(f"/api/analytics?{query_string}")

    assert response.status_code == 400
    assert response.json["error"] == "invalid_analytics_filter"
    assert response.headers["Cache-Control"] == "no-store"


def test_analytics_returns_empty_owner_scoped_results_for_unknown_company(
    analytics_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, _ = analytics_api_context
    _sign_in(client, user_id)

    response = client.get(
        "/api/analytics",
        query_string={"company_id": str(uuid.uuid4())},
    )

    assert response.status_code == 200
    analytics = response.json["analytics"]
    assert analytics["application_count"] == 0
    assert analytics["metrics"]["application_to_interview"]["rate"] is None


def test_analytics_requires_database_configuration(
    analytics_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, _ = analytics_api_context
    _sign_in(client, user_id)

    with client.application.app_context():
        client.application.extensions.pop("db_session_factory", None)
    response = client.get("/api/analytics")

    assert response.status_code == 503
    assert response.json["error"] == "database_not_configured"
