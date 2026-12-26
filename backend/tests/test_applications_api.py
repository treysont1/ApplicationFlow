from collections.abc import Iterator
from datetime import UTC, datetime
import uuid

import pytest
from flask.testing import FlaskClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app import create_app
from app.database import Base, create_session_factory
from app.domain.application_events import EVENT_TYPES
from app.models import (
    Application,
    ApplicationEmailLink,
    ApplicationEvent,
    Company,
    Email,
    OAuthAccount,
    User,
)


@pytest.fixture
def applications_api_context() -> Iterator[
    tuple[FlaskClient, sessionmaker[Session], uuid.UUID, uuid.UUID, uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    user_id = uuid.uuid4()
    email_id = uuid.uuid4()
    application_id = uuid.uuid4()
    event_id = uuid.uuid4()
    app = create_app()
    app.config.update(TESTING=True, SECRET_KEY="test-secret")
    app.extensions["db_session_factory"] = session_factory

    with session_factory.begin() as db:
        db.add(
            User(
                id=user_id,
                google_subject="applications-api-user",
                verified_email="person@example.com",
            )
        )
        db.flush()
        account = OAuthAccount(
            user_id=user_id,
            gmail_email="mailbox@example.com",
            granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            encrypted_access_token=b"encrypted-token",
        )
        db.add(account)
        db.flush()
        company = Company(
            user_id=user_id,
            name="Example Corp",
            normalized_name="example corp",
        )
        db.add(company)
        db.flush()
        db.add(
            Application(
                id=application_id,
                user_id=user_id,
                company_id=company.id,
                role="Software Engineering Intern",
                role_normalized="software engineering intern",
                internship_period="Summer 2027",
                internship_period_normalized="summer 2027",
            )
        )
        email = Email(
            id=email_id,
            oauth_account_id=account.id,
            user_id=account.user_id,
            gmail_message_id="private-gmail-id",
            received_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        db.add(email)
        db.flush()
        db.add(
            ApplicationEmailLink(
                application_id=application_id,
                email_id=email_id,
                user_id=user_id,
                link_origin="classification",
            )
        )
        db.add(
            ApplicationEvent(
                id=event_id,
                application_id=application_id,
                user_id=user_id,
                email_id=email_id,
                event_type="application_received",
                occurred_at=email.received_at,
                event_action="record",
                origin="classification",
            )
        )

    with app.test_client() as client:
        yield client, session_factory, user_id, application_id, event_id
    engine.dispose()


def _sign_in(client: FlaskClient, user_id: uuid.UUID) -> None:
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)


def test_application_list_requires_authentication(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, _, _, _ = applications_api_context

    response = client.get("/api/applications")

    assert response.status_code == 401
    assert response.json["error"] == "authentication_required"


def test_application_list_and_detail_return_owner_scoped_metadata(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, application_id, _ = applications_api_context
    _sign_in(client, user_id)

    list_response = client.get("/api/applications")
    detail_response = client.get(f"/api/applications/{application_id}")

    assert list_response.status_code == 200
    assert list_response.headers["Cache-Control"] == "no-store"
    assert list_response.json["event_types"] == list(EVENT_TYPES)
    assert len(list_response.json["applications"]) == 1
    assert list_response.json["applications"][0]["company_id"] == (
        detail_response.json["application"]["company_id"]
    )
    assert str(uuid.UUID(list_response.json["applications"][0]["company_id"])) == (
        list_response.json["applications"][0]["company_id"]
    )
    assert list_response.json["applications"][0]["current_status"] == (
        "application_received"
    )
    assert detail_response.status_code == 200
    detail = detail_response.json["application"]
    assert detail["emails"][0]["received_at"] == "2026-12-01T00:00:00"
    assert "private-gmail-id" not in str(detail)
    assert "body" not in str(detail).lower()

    _sign_in(client, uuid.uuid4())
    foreign_response = client.get(f"/api/applications/{application_id}")
    assert foreign_response.status_code == 404


def test_event_correction_api_replaces_and_retracts_without_mutating_history(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, session_factory, user_id, application_id, event_id = (
        applications_api_context
    )
    _sign_in(client, uuid.uuid4())
    foreign_response = client.put(
        f"/api/applications/{application_id}/events/{event_id}/correction",
        json={"action": "retract"},
    )
    assert foreign_response.status_code == 404

    _sign_in(client, user_id)

    replacement = client.put(
        f"/api/applications/{application_id}/events/{event_id}/correction",
        json={
            "action": "replace",
            "event_type": "under_review",
            "interview_round": None,
            "occurred_at": "2026-12-02T00:00:00Z",
        },
    )
    assert replacement.status_code == 200
    assert replacement.json["application"]["current_status"] == "under_review"
    prior = next(
        event
        for event in replacement.json["application"]["events"]
        if event["id"] == str(event_id)
    )
    assert prior["is_superseded"] is True

    new_event_id = uuid.UUID(
        next(
            event["id"]
            for event in replacement.json["application"]["events"]
            if event["supersedes_event_id"] == str(event_id)
        )
    )
    retraction = client.put(
        f"/api/applications/{application_id}/events/{new_event_id}/correction",
        json={"action": "retract"},
    )
    assert retraction.status_code == 200
    assert retraction.json["application"]["current_status"] is None
    with session_factory() as db:
        assert db.get(ApplicationEvent, event_id) is not None
        assert db.get(ApplicationEvent, new_event_id) is not None


def test_split_api_rejects_an_email_not_linked_to_the_application(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, application_id, _ = applications_api_context
    _sign_in(client, user_id)

    response = client.post(
        f"/api/applications/{application_id}/split",
        json={
            "company": "Example Corp",
            "role": "Data Engineering Intern",
            "internship_period": "Summer 2027",
            "move_email_ids": [str(uuid.uuid4())],
            "shared_email_ids": [],
        },
    )

    assert response.status_code == 404
    assert response.json["error"] == "application_email_not_found"


def test_split_api_removes_source_when_all_emails_are_moved(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, session_factory, user_id, application_id, _ = applications_api_context
    _sign_in(client, user_id)
    with session_factory() as db:
        email_id = db.scalar(
            select(ApplicationEmailLink.email_id).where(
                ApplicationEmailLink.application_id == application_id
            )
        )
    assert email_id is not None

    response = client.post(
        f"/api/applications/{application_id}/split",
        json={
            "company": "Example Corp",
            "role": "Data Engineering Intern",
            "internship_period": "Summer 2027",
            "move_email_ids": [str(email_id)],
            "shared_email_ids": [],
        },
    )

    assert response.status_code == 200
    assert [email["id"] for email in response.json["application"]["emails"]] == [
        str(email_id)
    ]
    assert client.get(f"/api/applications/{application_id}").status_code == 404


def test_merge_api_cannot_delete_an_application_owned_by_another_user(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, session_factory, user_id, target_id, _ = applications_api_context
    foreign_source_id = uuid.uuid4()
    with session_factory.begin() as db:
        other_user = User(
            google_subject="foreign-application-owner",
            verified_email="other@example.com",
        )
        db.add(other_user)
        db.flush()
        company = Company(
            user_id=other_user.id,
            name="Other Corp",
            normalized_name="other corp",
        )
        db.add(company)
        db.flush()
        db.add(
            Application(
                id=foreign_source_id,
                user_id=other_user.id,
                company_id=company.id,
                role="Software Engineering Intern",
                role_normalized="software engineering intern",
                internship_period="Summer 2027",
                internship_period_normalized="summer 2027",
            )
        )
    _sign_in(client, user_id)

    response = client.post(
        f"/api/applications/{target_id}/merge",
        json={"source_application_id": str(foreign_source_id)},
    )

    assert response.status_code == 404
    assert response.json["error"] == "application_not_found"
    with session_factory() as db:
        assert db.get(Application, foreign_source_id) is not None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("company", "x" * 256),
        ("role", "x" * 256),
        ("internship_period", "x" * 121),
    ],
)
def test_split_api_rejects_identity_text_that_exceeds_storage_limits(
    applications_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
        uuid.UUID,
    ],
    field: str,
    value: str,
) -> None:
    client, _, user_id, application_id, _ = applications_api_context
    _sign_in(client, user_id)
    payload: dict[str, object] = {
        "company": "Example Corp",
        "role": "Data Engineering Intern",
        "internship_period": "Summer 2027",
        "move_email_ids": [],
        "shared_email_ids": [],
    }
    payload[field] = value

    response = client.post(
        f"/api/applications/{application_id}/split",
        json=payload,
    )

    assert response.status_code == 400
    assert response.json["error"] == {
        "company": "company_too_long",
        "role": "role_too_long",
        "internship_period": "internship_period_too_long",
    }[field]
