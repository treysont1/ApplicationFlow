from collections.abc import Iterator
from datetime import UTC, datetime
import uuid

import pytest
from cryptography.fernet import Fernet
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app import create_app
from app.database import Base, create_session_factory
from app.models import OAuthAccount, SyncRun, User
from app.services.gmail_sync import GmailSyncError


@pytest.fixture
def sync_api_client() -> Iterator[
    tuple[FlaskClient, Flask, sessionmaker[Session], uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    app = create_app()
    user_id = uuid.uuid4()
    app.config.update(
        TESTING=True,
        SECRET_KEY="test-flask-secret",
        GOOGLE_CLIENT_ID="test-client-id",
        GOOGLE_CLIENT_SECRET="test-client-secret",
        GOOGLE_REDIRECT_URI="http://127.0.0.1:5000/api/auth/google/callback",
        FRONTEND_URL="http://127.0.0.1:5173",
        GOOGLE_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode("ascii"),
    )
    app.extensions["db_session_factory"] = session_factory

    with app.test_client() as client:
        yield client, app, session_factory, user_id

    engine.dispose()


def test_sync_endpoint_requires_a_signed_in_user(
    sync_api_client: tuple[
        FlaskClient,
        Flask,
        sessionmaker[Session],
        uuid.UUID,
    ],
) -> None:
    client, _, _, _ = sync_api_client

    response = client.post("/api/sync", json={})

    assert response.status_code == 401
    assert response.json["error"] == "authentication_required"
    assert response.headers["Cache-Control"] == "no-store"


def test_sync_endpoint_passes_extended_lookback_confirmation(
    sync_api_client: tuple[
        FlaskClient,
        Flask,
        sessionmaker[Session],
        uuid.UUID,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, user_id = sync_api_client
    calls: list[tuple[uuid.UUID, int, bool]] = []

    class FakeSyncService:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def run_sync(
            self,
            actual_user_id: uuid.UUID,
            lookback_months: int,
            confirm_extended_lookback: bool,
        ) -> dict[str, object]:
            calls.append(
                (
                    actual_user_id,
                    lookback_months,
                    confirm_extended_lookback,
                )
            )
            return {"status": "completed"}

    monkeypatch.setattr("app.api.sync.GmailSyncService", FakeSyncService)
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)

    response = client.post(
        "/api/sync",
        json={
            "lookback_months": 24,
            "confirm_extended_lookback": True,
        },
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json == {"sync_run": {"status": "completed"}}
    assert calls == [(user_id, 24, True)]


def test_sync_endpoint_rejects_long_lookback_without_confirmation(
    sync_api_client: tuple[
        FlaskClient,
        Flask,
        sessionmaker[Session],
        uuid.UUID,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, user_id = sync_api_client

    class FakeSyncService:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def run_sync(
            self,
            actual_user_id: uuid.UUID,
            lookback_months: int,
            confirm_extended_lookback: bool,
        ) -> dict[str, object]:
            raise GmailSyncError("extended_lookback_confirmation_required")

    monkeypatch.setattr("app.api.sync.GmailSyncService", FakeSyncService)
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)

    response = client.post(
        "/api/sync",
        json={
            "lookback_months": 24,
            "confirm_extended_lookback": False,
        },
    )

    assert response.status_code == 400
    assert response.json["error"] == "extended_lookback_confirmation_required"


def test_sync_status_returns_only_the_latest_summary_for_the_session_user(
    sync_api_client: tuple[
        FlaskClient,
        Flask,
        sessionmaker[Session],
        uuid.UUID,
    ],
) -> None:
    client, _, session_factory, user_id = sync_api_client
    now = datetime(2026, 12, 22, tzinfo=UTC)
    with session_factory.begin() as db:
        user = User(
            id=user_id,
            google_subject="google-subject",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        account = OAuthAccount(
            user_id=user.id,
            gmail_email="mailbox@example.com",
            granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            encrypted_access_token=b"encrypted-access",
        )
        db.add(account)
        db.flush()
        db.add(
            SyncRun(
                oauth_account_id=account.id,
                requested_start_at=datetime(2026, 6, 22, tzinfo=UTC),
                requested_end_at=now,
                status="completed",
                started_at=now,
                finished_at=now,
                pages_processed=2,
                messages_found=5,
                messages_inserted=4,
                messages_duplicate=1,
                messages_skipped=0,
                messages_failed=0,
                error_categories=[],
            )
        )
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)

    response = client.get("/api/sync/status")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["connection_status"] == "connected"
    assert response.json["sync_run"]["status"] == "completed"
    assert response.json["sync_run"]["messages_inserted"] == 4
    assert response.json["sync_run"]["last_progress_at"].endswith("+00:00")
    assert "gmail_message_id" not in response.json["sync_run"]


def test_cancel_sync_requests_cancellation_for_the_signed_in_users_run(
    sync_api_client: tuple[
        FlaskClient,
        Flask,
        sessionmaker[Session],
        uuid.UUID,
    ],
) -> None:
    client, _, session_factory, user_id = sync_api_client
    now = datetime(2026, 12, 22, tzinfo=UTC)
    with session_factory.begin() as db:
        user = User(
            id=user_id,
            google_subject="google-subject",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        account = OAuthAccount(
            user_id=user.id,
            gmail_email="mailbox@example.com",
            granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            encrypted_access_token=b"encrypted-access",
        )
        db.add(account)
        db.flush()
        db.add(
            SyncRun(
                oauth_account_id=account.id,
                requested_start_at=datetime(2026, 6, 22, tzinfo=UTC),
                requested_end_at=now,
                status="running",
                started_at=now,
                last_progress_at=now,
                error_categories=[],
            )
        )
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)

    response = client.post("/api/sync/cancel")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["sync_run"]["status"] == "running"
    assert response.json["sync_run"]["cancel_requested"] is True
    assert response.json["sync_run"]["performance_metrics"][
        "gmail_metadata_list_attempts"
    ] == 0
    with session_factory() as db:
        run = db.scalar(select(SyncRun))
    assert run is not None
    assert run.cancel_requested is True


def test_sync_status_reports_reauthorization_even_without_a_sync_run(
    sync_api_client: tuple[
        FlaskClient,
        Flask,
        sessionmaker[Session],
        uuid.UUID,
    ],
) -> None:
    client, _, session_factory, user_id = sync_api_client
    with session_factory.begin() as db:
        user = User(
            id=user_id,
            google_subject="google-subject",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        db.add(
            OAuthAccount(
                user_id=user.id,
                gmail_email="mailbox@example.com",
                granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
                encrypted_access_token=b"encrypted-access",
                connection_status="reauthorization_required",
            )
        )
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(user_id)

    response = client.get("/api/sync/status")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json == {
        "connection_status": "reauthorization_required",
        "sync_run": None,
    }
