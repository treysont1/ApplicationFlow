import base64
import hashlib
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import Config, create_app
from app.database import Base, create_session_factory
from app.integrations.google.gmail import GmailAPIError
from app.integrations.google.oauth import GoogleIdentity, GoogleOAuthGrant
from app.models import OAuthAccount, User
from app.security.tokens import TokenCipher
from app.services.auth import save_google_connection


@pytest.fixture
def oauth_client(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[FlaskClient, Flask, sessionmaker[Session]]]:
    monkeypatch.setattr(
        "app.api.auth.GmailAdapter.get_profile_email",
        lambda self: "mailbox@example.com",
    )
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    app = create_app()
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
        yield client, app, session_factory

    engine.dispose()


def _grant(refresh_token: str | None = "refresh-token") -> GoogleOAuthGrant:
    return GoogleOAuthGrant(
        identity=GoogleIdentity("google-subject", "person@example.com"),
        access_token="secret-access-token",
        refresh_token=refresh_token,
        access_token_expires_at=None,
        granted_scopes=("openid", "email", "https://www.googleapis.com/auth/gmail.readonly"),
    )


def test_app_factory_wires_database_session_factory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "applicationflow.sqlite"
    monkeypatch.setattr(Config, "DATABASE_URL", f"sqlite+pysqlite:///{database_path}")

    app = create_app()
    engine = app.extensions["database_engine"]
    try:
        with app.extensions["db_session_factory"]() as db:
            assert db.execute(select(1)).scalar_one() == 1
    finally:
        engine.dispose()


def test_start_route_redirects_with_state_nonce_and_pkce(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
) -> None:
    client, _, _ = oauth_client

    response = client.get("/api/auth/google/start")
    location = urlparse(response.headers["Location"])
    query = parse_qs(location.query)
    with client.session_transaction() as browser_session:
        transaction = browser_session["google_oauth_transaction"]

    expected_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(transaction["code_verifier"].encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    assert response.status_code == 302
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert location.hostname == "accounts.google.com"
    assert query["state"] == [transaction["state"]]
    assert query["nonce"] == [transaction["nonce"]]
    assert query["code_challenge"] == [expected_challenge]
    assert query["code_challenge_method"] == ["S256"]
    assert query["prompt"] == ["select_account"]
    session_cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in session_cookie
    assert "SameSite=Lax" in session_cookie


def test_start_requests_consent_when_previous_exchange_required_a_refresh_token(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
) -> None:
    client, _, _ = oauth_client
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_force_consent"] = True

    response = client.get("/api/auth/google/start")
    query = parse_qs(urlparse(response.headers["Location"]).query)

    assert query["prompt"] == ["consent select_account"]


def test_start_avoids_reconsent_for_an_existing_refresh_token(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
) -> None:
    client, app, session_factory = oauth_client
    token_cipher = TokenCipher(app.config["GOOGLE_TOKEN_ENCRYPTION_KEY"])
    connection = save_google_connection(
        session_factory,
        token_cipher,
        _grant(),
        "mailbox@example.com",
        None,
    )
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(connection.user_id)

    response = client.get("/api/auth/google/start")
    query = parse_qs(urlparse(response.headers["Location"]).query)

    assert query["prompt"] == ["select_account"]


def test_callback_rejects_mismatched_state_without_exchanging_code(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _ = oauth_client

    def fail_if_called(*args: object, **kwargs: object) -> GoogleOAuthGrant:
        raise AssertionError("The provider callback must not be exchanged.")

    monkeypatch.setattr("app.api.auth.complete_google_authorization", fail_if_called)
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_transaction"] = {
            "state": "expected-state",
            "nonce": "expected-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()),
            "user_id": None,
        }

    response = client.get(
        "/api/auth/google/callback?state=attacker-state&code=authorization-code"
    )

    assert response.status_code == 302
    assert parse_qs(urlparse(response.headers["Location"]).query) == {
        "google_oauth": ["error"],
        "reason": ["invalid_state"],
    }


@pytest.mark.parametrize(
    ("query", "expected_reason", "created_at"),
    [
        ("error=access_denied", "access_denied", None),
        ("code=authorization-code", "authorization_expired", 0),
    ],
)
def test_callback_reports_denial_and_expired_transactions(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    query: str,
    expected_reason: str,
    created_at: int | None,
) -> None:
    client, _, _ = oauth_client
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_transaction"] = {
            "state": "valid-state",
            "nonce": "valid-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()) if created_at is None else created_at,
            "user_id": None,
        }

    response = client.get(
        f"/api/auth/google/callback?state=valid-state&{query}"
    )

    assert parse_qs(urlparse(response.headers["Location"]).query)["reason"] == [
        expected_reason
    ]
    with client.session_transaction() as browser_session:
        assert "google_oauth_transaction" not in browser_session


def test_callback_saves_connection_without_returning_tokens(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, session_factory = oauth_client
    grant = _grant()
    monkeypatch.setattr(
        "app.api.auth.complete_google_authorization",
        lambda *args: grant,
    )
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_transaction"] = {
            "state": "valid-state",
            "nonce": "valid-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()),
            "user_id": None,
        }

    response = client.get(
        "/api/auth/google/callback?state=valid-state&code=authorization-code"
    )

    with session_factory() as db:
        user = db.scalar(select(User))
        account = db.scalar(select(OAuthAccount))
    with client.session_transaction() as browser_session:
        authenticated_user_id = browser_session["user_id"]

    assert response.status_code == 302
    assert response.headers["Location"] == (
        "http://127.0.0.1:5173/?google_oauth=connected"
    )
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Cache-Control"] == "no-store"
    assert "secret-access-token" not in response.headers["Location"]
    assert "refresh-token" not in response.headers["Location"]
    assert authenticated_user_id == str(user.id)
    assert account.gmail_email == "mailbox@example.com"
    assert TokenCipher(
        client.application.config["GOOGLE_TOKEN_ENCRYPTION_KEY"]
    ).decrypt(account.encrypted_access_token) == "secret-access-token"


def test_callback_does_not_save_connection_when_gmail_profile_lookup_fails(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, session_factory = oauth_client

    def fail_profile_lookup(self: object) -> str:
        raise GmailAPIError("gmail_permission_denied", 403)

    monkeypatch.setattr(
        "app.api.auth.GmailAdapter.get_profile_email",
        fail_profile_lookup,
    )
    monkeypatch.setattr(
        "app.api.auth.complete_google_authorization",
        lambda *args: _grant(),
    )
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_transaction"] = {
            "state": "valid-state",
            "nonce": "valid-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()),
            "user_id": None,
        }

    response = client.get(
        "/api/auth/google/callback?state=valid-state&code=authorization-code"
    )

    with session_factory() as db:
        assert db.scalar(select(User)) is None
        assert db.scalar(select(OAuthAccount)) is None
    assert parse_qs(urlparse(response.headers["Location"]).query)["reason"] == [
        "gmail_permission_denied"
    ]


def test_callback_logs_database_error_metadata_without_sensitive_details(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, _, _ = oauth_client
    monkeypatch.setattr(
        "app.api.auth.complete_google_authorization",
        lambda *args: _grant(),
    )

    def fail_persistence(*args: object, **kwargs: object) -> None:
        raise SQLAlchemyError("sensitive SQL parameters")

    monkeypatch.setattr("app.api.auth.save_google_connection", fail_persistence)
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_transaction"] = {
            "state": "valid-state",
            "nonce": "valid-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()),
            "user_id": None,
        }

    response = client.get(
        "/api/auth/google/callback?state=valid-state&code=authorization-code"
    )

    assert parse_qs(urlparse(response.headers["Location"]).query)["reason"] == [
        "database_unavailable"
    ]
    assert "exception_type=SQLAlchemyError" in caplog.text
    assert "sensitive SQL parameters" not in caplog.text


def test_callback_cannot_replace_the_session_identity(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, session_factory = oauth_client
    existing_user = User(
        google_subject="existing-subject",
        verified_email="existing@example.com",
    )
    with session_factory.begin() as db:
        db.add(existing_user)
        db.flush()

    grant = _grant()
    monkeypatch.setattr(
        "app.api.auth.complete_google_authorization",
        lambda *args: grant,
    )
    with client.session_transaction() as browser_session:
        browser_session["user_id"] = str(existing_user.id)
        browser_session["google_oauth_transaction"] = {
            "state": "valid-state",
            "nonce": "valid-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()),
            "user_id": str(existing_user.id),
        }

    response = client.get(
        "/api/auth/google/callback?state=valid-state&code=authorization-code"
    )

    with session_factory() as db:
        assert db.scalar(select(OAuthAccount)) is None
        assert db.scalar(select(User).where(User.google_subject == "google-subject")) is None
    assert parse_qs(urlparse(response.headers["Location"]).query)["reason"] == [
        "signed_in_identity_mismatch"
    ]


def test_callback_retries_with_consent_when_initial_grant_has_no_refresh_token(
    oauth_client: tuple[FlaskClient, Flask, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, session_factory = oauth_client
    monkeypatch.setattr(
        "app.api.auth.complete_google_authorization",
        lambda *args: _grant(refresh_token=None),
    )
    with client.session_transaction() as browser_session:
        browser_session["google_oauth_transaction"] = {
            "state": "valid-state",
            "nonce": "valid-nonce",
            "code_verifier": "code-verifier",
            "created_at": int(time.time()),
            "user_id": None,
        }

    response = client.get(
        "/api/auth/google/callback?state=valid-state&code=authorization-code"
    )

    with client.session_transaction() as browser_session:
        assert browser_session["google_oauth_force_consent"] is True
    with session_factory() as db:
        assert db.scalar(select(User)) is None
        assert db.scalar(select(OAuthAccount)) is None
    assert parse_qs(urlparse(response.headers["Location"]).query)["reason"] == [
        "refresh_token_required"
    ]
