from collections.abc import Iterator
from datetime import UTC, datetime
import uuid

import pytest
from cryptography.fernet import Fernet
from flask.testing import FlaskClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app import create_app
from app.database import Base, create_session_factory
from app.integrations.google.gmail import GmailAPIError, GmailMessageContent
from app.models import Application, Email, EmailClassification, OAuthAccount, User
from app.services.google_tokens import TokenLifecycleService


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
    app.config.update(
        TESTING=True,
        SECRET_KEY="test-secret",
        GOOGLE_CLIENT_ID="test-client",
        GOOGLE_CLIENT_SECRET="test-secret",
        GOOGLE_REDIRECT_URI="http://localhost:5000/api/auth/google/callback",
        FRONTEND_URL="http://localhost:5173",
        GOOGLE_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode("ascii"),
    )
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
            user_id=account.user_id,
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


def test_review_preview_and_correction_complete_review_loop(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, user_id, classification_id = (
        classification_api_context
    )
    _sign_in(client, user_id)
    requested_message_ids: list[str] = []

    def fresh_credentials(
        _service: TokenLifecycleService,
        requested_user_id: uuid.UUID,
    ) -> object:
        assert requested_user_id == user_id
        return object()

    class FakeGmailAdapter:
        def __init__(self, _credentials: object) -> None:
            pass

        def get_message_content(self, message_id: str) -> GmailMessageContent:
            requested_message_ids.append(message_id)
            return GmailMessageContent(
                message_id=message_id,
                sender="Recruiting <jobs@example.com>",
                subject="Application update",
                body_text="Your application is under review.",
            )

    monkeypatch.setattr(
        TokenLifecycleService,
        "get_fresh_credentials",
        fresh_credentials,
    )
    monkeypatch.setattr(
        "app.services.classification_preview.GmailAdapter",
        FakeGmailAdapter,
    )

    queue_response = client.get("/api/classifications/review")
    assert queue_response.status_code == 200
    assert len(queue_response.json["classifications"]) == 1
    assert requested_message_ids == []

    preview_response = client.get(
        f"/api/classifications/{classification_id}/preview"
    )
    assert preview_response.status_code == 200
    assert preview_response.headers["Cache-Control"] == "no-store"
    assert preview_response.json["preview"] == {
        "sender": "Recruiting <jobs@example.com>",
        "subject": "Application update",
        "body_text": "Your application is under review.",
        "received_at": "2026-12-01T00:00:00",
    }
    assert requested_message_ids == ["message-id"]

    correction = _valid_correction()
    correction["role"] = "Platform Engineering Intern"
    correction_response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": correction},
    )
    assert correction_response.status_code == 200
    assert correction_response.json["classification"]["current_result"] == correction

    remaining_queue = client.get("/api/classifications/review")
    assert remaining_queue.json == {"classifications": []}
    with session_factory() as db:
        classification = db.get(EmailClassification, classification_id)
        assert classification is not None
        assert classification.ai_result is not None
        assert classification.ai_result["role"] is None
        assert classification.human_correction == correction
        assert "Your application is under review." not in str(
            classification.ai_result
        )
        assert "Your application is under review." not in str(
            classification.human_correction
        )


def test_review_preview_requires_authentication(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, _, classification_id = classification_api_context

    response = client.get(
        f"/api/classifications/{classification_id}/preview"
    )

    assert response.status_code == 401
    assert response.json["error"] == "authentication_required"


def test_review_preview_does_not_fetch_another_users_message(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, classification_id = classification_api_context
    _sign_in(client, uuid.uuid4())

    def unexpected_credentials(
        _service: TokenLifecycleService,
        _user_id: uuid.UUID,
    ) -> object:
        raise AssertionError("Credentials must not be requested.")

    monkeypatch.setattr(
        TokenLifecycleService,
        "get_fresh_credentials",
        unexpected_credentials,
    )

    response = client.get(
        f"/api/classifications/{classification_id}/preview"
    )

    assert response.status_code == 404
    assert response.json["error"] == "classification_not_found"


def test_review_preview_reports_missing_gmail_message(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, user_id, classification_id = classification_api_context
    _sign_in(client, user_id)

    def fresh_credentials(
        _service: TokenLifecycleService,
        _user_id: uuid.UUID,
    ) -> object:
        return object()

    class MissingGmailAdapter:
        def __init__(self, _credentials: object) -> None:
            pass

        def get_message_content(self, _message_id: str) -> GmailMessageContent:
            raise GmailAPIError("gmail_resource_not_found", 404)

    monkeypatch.setattr(
        TokenLifecycleService,
        "get_fresh_credentials",
        fresh_credentials,
    )
    monkeypatch.setattr(
        "app.services.classification_preview.GmailAdapter",
        MissingGmailAdapter,
    )

    response = client.get(
        f"/api/classifications/{classification_id}/preview"
    )

    assert response.status_code == 404
    assert response.json["error"] == "gmail_message_not_found"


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


def test_correction_api_rejects_text_over_storage_limit_before_persistence(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, session_factory, user_id, classification_id = (
        classification_api_context
    )
    _sign_in(client, user_id)
    correction = _valid_correction()
    correction["company"] = "x" * 256

    response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": correction},
    )

    assert response.status_code == 400
    assert response.json["error"] == "invalid_correction"
    with session_factory() as db:
        classification = db.get(EmailClassification, classification_id)
        assert classification is not None
        assert classification.human_correction is None


def test_correction_api_can_confirm_a_non_recruiting_message(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, _, user_id, classification_id = classification_api_context
    _sign_in(client, user_id)
    correction = {
        "is_recruiting_related": False,
        "company": None,
        "role": None,
        "internship_period": None,
        "event_type": None,
        "interview_round": None,
    }

    response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": correction},
    )

    assert response.status_code == 200
    assert response.json["classification"]["review_status"] == "corrected"
    assert response.json["classification"]["current_result"] == correction
    assert client.get("/api/classifications/review").json == {
        "classifications": []
    }


def test_correction_api_can_explicitly_confirm_an_incomplete_application(
    classification_api_context: tuple[
        FlaskClient,
        sessionmaker[Session],
        uuid.UUID,
        uuid.UUID,
    ],
) -> None:
    client, session_factory, user_id, classification_id = (
        classification_api_context
    )
    _sign_in(client, user_id)
    correction = _valid_correction()
    correction["role"] = None

    response = client.put(
        f"/api/classifications/{classification_id}/correction",
        json={"correction": correction, "confirm_incomplete": True},
    )

    assert response.status_code == 200
    assert response.json["classification"]["review_status"] == "corrected"
    with session_factory() as db:
        applications = db.scalars(
            select(Application).where(Application.user_id == user_id)
        ).all()
    assert len(applications) == 1
    assert applications[0].role is None
    assert applications[0].internship_period == "Summer 2027"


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
