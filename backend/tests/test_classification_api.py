from collections.abc import Iterator
from datetime import UTC, datetime
import uuid

import pytest
from flask.testing import FlaskClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app import create_app
from app.database import Base, create_session_factory
from app.models import Email, EmailClassification, OAuthAccount, User


@pytest.fixture
def classification_api_context() -> Iterator[
    tuple[FlaskClient, sessionmaker[Session], uuid.UUID, uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    app = create_app()
    user_id = uuid.uuid4()
    email_id = uuid.uuid4()
    classification_id = uuid.uuid4()
    app.config.update(TESTING=True, SECRET_KEY="test-secret")
    app.extensions["db_session_factory"] = session_factory

    with session_factory.begin() as db:
        user = User(
            id=user_id,
            google_subject="classification-api-user",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        account = OAuthAccount(
            user_id=user.id,
            gmail_email="mailbox@example.com",
            granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            encrypted_access_token=b"encrypted-token",
        )
        db.add(account)
        db.flush()
        email = Email(
            id=email_id,
            oauth_account_id=account.id,
            gmail_message_id="message-id",
            received_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        db.add(email)
        db.flush()
        db.add(
            EmailClassification(
                id=classification_id,
                email_id=email.id,
                ai_result={
                    "is_recruiting_related": True,
                    "company": "Example Corp",
                    "role": None,
                    "internship_period": "Summer 2027",
                    "event_type": "application_received",
                    "interview_round": None,
                    "confidence": 0.72,
                },
                human_correction=None,
                review_status="review_required",
                review_reasons=["role_missing", "confidence_below_threshold"],
            )
        )

    with app.test_client() as client:
        yield client, session_factory, user_id, classification_id

    engine.dispose()


def _valid_correction() -> dict[str, object]:
    return {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
    }


def _sign_in(client: FlaskClient, user_id: uuid.UUID) -> None:
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)


def test_review_queue_requires_authentication(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, _, _ = classification_api_context

    response = client.get("/api/classifications/review")

    assert response.status_code == 401
    assert response.json["error"] == "authentication_required"


def test_review_queue_returns_only_user_owned_classifications(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, classification_id = classification_api_context
    _sign_in(client, user_id)

    response = client.get("/api/classifications/review")

    assert response.status_code == 200
    classification = response.json["classifications"][0]
    assert classification["id"] == str(classification_id)
    assert classification["review_status"] == "review_required"
    assert classification["current_result"] == classification["ai_result"]
    assert "message_body" not in response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "no-store"

    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(uuid.uuid4())
    other_user_response = client.get("/api/classifications/review")
    assert other_user_response.json == {"classifications": []}


def test_correction_api_makes_human_result_authoritative(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, classification_id = classification_api_context
    _sign_in(client, user_id)

    response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": _valid_correction()},
    )

    assert response.status_code == 200
    classification = response.json["classification"]
    assert classification["review_status"] == "corrected"
    assert classification["ai_result"]["role"] is None
    assert classification["human_correction"] == _valid_correction()
    assert classification["current_result"] == _valid_correction()
    assert classification["review_reasons"] == []
    assert response.headers["Cache-Control"] == "no-store"


def test_correction_api_rejects_incomplete_and_foreign_corrections(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, classification_id = classification_api_context
    _sign_in(client, user_id)

    incomplete = _valid_correction()
    incomplete["role"] = None
    invalid_response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": incomplete},
    )
    assert invalid_response.status_code == 400
    assert invalid_response.json["error"] == "invalid_correction"

    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(uuid.uuid4())
    foreign_response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": _valid_correction()},
    )
    assert foreign_response.status_code == 404
    assert foreign_response.json["error"] == "classification_not_found"
