from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app import create_app
from app.database import Base, create_session_factory
from app.integrations.google.gmail import (
    GmailMessageContent,
    GmailMessageMetadata,
    GmailMessagePage,
)
from app.integrations.google.oauth import GoogleIdentity, GoogleOAuthGrant
from app.models import Application, Email, EmailClassification


def test_mvp_flow_connects_syncs_reviews_and_reports_analytics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory: sessionmaker[Session] = create_session_factory(engine)
    app = create_app()
    app.config.update(
        TESTING=True,
        SECRET_KEY="mvp-flow-test-secret",
        GOOGLE_CLIENT_ID="test-client-id",
        GOOGLE_CLIENT_SECRET="test-client-secret",
        GOOGLE_REDIRECT_URI="http://localhost:5000/api/auth/google/callback",
        FRONTEND_URL="http://localhost:5173",
        GOOGLE_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode("ascii"),
    )
    app.extensions["db_session_factory"] = session_factory

    now = datetime.now(UTC).replace(microsecond=0)
    messages = {
        "application-message": (
            now - timedelta(days=2),
            "We received your application for this internship.",
        ),
        "interview-message": (
            now - timedelta(days=1),
            "We would like to invite you to an interview.",
        ),
    }
    grant = GoogleOAuthGrant(
        identity=GoogleIdentity("mvp-flow-google-user", "person@example.com"),
        access_token="test-access-token",
        refresh_token="test-refresh-token",
        access_token_expires_at=datetime(2099, 1, 1, tzinfo=UTC),
        granted_scopes=(
            "openid",
            "email",
            "https://www.googleapis.com/auth/gmail.readonly",
        ),
    )

    class ProfileGmailAdapter:
        def __init__(self, _credentials: object) -> None:
            pass

        def get_profile_email(self) -> str:
            return "mailbox@example.com"

    class FakeGmailAdapter:
        def __init__(self, _credentials: object) -> None:
            pass

        def list_messages(
            self,
            _query: str,
            _page_token: str | None = None,
        ) -> GmailMessagePage:
            return GmailMessagePage(tuple(messages), None)

        def get_message_metadata(self, message_id: str) -> GmailMessageMetadata:
            received_at, _ = messages[message_id]
            return GmailMessageMetadata(
                message_id,
                int(received_at.timestamp() * 1000),
            )

        def get_message_content(self, message_id: str) -> GmailMessageContent:
            _, body_text = messages[message_id]
            return GmailMessageContent(
                message_id=message_id,
                sender="Recruiting <jobs@example.com>",
                subject="Application update",
                body_text=body_text,
            )

    class FakeClassifier:
        def classify(self, message_text: str) -> Mapping[str, object]:
            event_type = (
                "interview"
                if "invite you to an interview" in message_text
                else "application_received"
            )
            return {
                "is_recruiting_related": True,
                "company": "Example Corp",
                "role": "Software Engineering Intern",
                "internship_period": "Summer 2027",
                "event_type": event_type,
                "interview_round": 1 if event_type == "interview" else None,
                "confidence": 0.99,
            }

    monkeypatch.setattr(
        "app.api.auth.complete_google_authorization",
        lambda *_args: grant,
    )
    monkeypatch.setattr(
        "app.api.auth.GmailAdapter",
        ProfileGmailAdapter,
    )
    monkeypatch.setattr(
        "app.api.sync.MLXStructuredClassifier",
        FakeClassifier,
    )
    monkeypatch.setattr(
        "app.services.gmail_sync.GmailAdapter",
        FakeGmailAdapter,
    )
    monkeypatch.setattr(
        "app.services.classification_preview.GmailAdapter",
        FakeGmailAdapter,
    )

    try:
        with app.test_client() as client:
            start_response = client.get("/api/auth/google/start")
            assert start_response.status_code == 302
            with client.session_transaction() as browser_session:
                state = browser_session["google_oauth_transaction"]["state"]

            callback_response = client.get(
                f"/api/auth/google/callback?state={state}&code=test-code"
            )
            assert callback_response.status_code == 302
            assert callback_response.headers["Location"].endswith(
                "?google_oauth=connected"
            )

            sync_response = client.post("/api/sync", json={})
            assert sync_response.status_code == 200
            assert sync_response.json["sync_run"]["status"] == "completed"
            assert sync_response.json["sync_run"]["messages_inserted"] == 2

            review_response = client.get("/api/classifications/review")
            assert review_response.status_code == 200
            review_items = review_response.json["classifications"]
            assert len(review_items) == 2
            classifications_by_event = {
                item["ai_result"]["event_type"]: item for item in review_items
            }

            for event_type, classification in classifications_by_event.items():
                classification_id = classification["id"]
                preview_response = client.get(
                    f"/api/classifications/{classification_id}/preview"
                )
                assert preview_response.status_code == 200
                assert preview_response.headers["Cache-Control"] == "no-store"

                correction = {
                    "is_recruiting_related": True,
                    "company": "Example Corp",
                    "role": "Software Engineering Intern",
                    "internship_period": "Summer 2027",
                    "event_type": event_type,
                    "interview_round": 1 if event_type == "interview" else None,
                }
                correction_response = client.put(
                    f"/api/classifications/{classification_id}/correction",
                    json={"correction": correction},
                )
                assert correction_response.status_code == 200
                assert (
                    correction_response.json["classification"]["current_result"]
                    == correction
                )

            assert client.get("/api/classifications/review").json == {
                "classifications": []
            }

            applications_response = client.get("/api/applications")
            assert applications_response.status_code == 200
            applications = applications_response.json["applications"]
            assert len(applications) == 1
            application = applications[0]
            assert application["current_status"] == "interview"
            assert {
                event["event_type"]
                for event in application["events"]
                if not event["is_superseded"]
            } == {"application_received", "interview"}

            analytics_response = client.get("/api/analytics")
            assert analytics_response.status_code == 200
            analytics = analytics_response.json["analytics"]
            assert analytics["application_count"] == 1
            assert analytics["metrics"]["application_to_interview"] == {
                "numerator": 1,
                "denominator": 1,
                "rate": 1.0,
            }
            assert analytics["sankey_paths"][0]["stages"] == [
                "application_received",
                "interview_round_1",
            ]

        with session_factory() as db:
            assert len(db.scalars(select(Email)).all()) == 2
            assert len(db.scalars(select(Application)).all()) == 1
            classifications = db.scalars(select(EmailClassification)).all()
            assert len(classifications) == 2
            assert all(
                classification.ai_result is not None
                and classification.human_correction is not None
                for classification in classifications
            )
            assert "body_text" not in Email.__table__.columns
    finally:
        engine.dispose()
