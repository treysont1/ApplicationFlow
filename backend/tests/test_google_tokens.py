from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_session_factory
from app.integrations.google.oauth import GoogleIdentity, GoogleOAuthGrant
from app.models import OAuthAccount
from app.security.tokens import TokenCipher
from app.services.auth import save_google_connection
from app.services.google_tokens import TokenLifecycleError, TokenLifecycleService


@pytest.fixture
def session_factory() -> Iterator[sessionmaker[Session]]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    yield create_session_factory(engine)
    engine.dispose()


@pytest.fixture
def token_cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode("ascii"))


@pytest.fixture
def google_config() -> dict[str, str]:
    return {
        "GOOGLE_CLIENT_ID": "client-id",
        "GOOGLE_CLIENT_SECRET": "client-secret",
    }


def _save_expired_connection(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
) -> UUID:
    grant = GoogleOAuthGrant(
        identity=GoogleIdentity("google-subject", "person@example.com"),
        access_token="old-access-token",
        refresh_token="old-refresh-token",
        access_token_expires_at=datetime(2000, 1, 1, tzinfo=UTC),
        granted_scopes=(
            "openid",
            "email",
            "https://www.googleapis.com/auth/gmail.readonly",
        ),
    )
    return save_google_connection(
        session_factory,
        token_cipher,
        grant,
        "mailbox@example.com",
        None,
    ).user_id


def test_refresh_persists_rotated_tokens_encrypted(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
    google_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = _save_expired_connection(session_factory, token_cipher)
    future_expiry = datetime(2099, 1, 1)
    granted_scopes = (
        "openid",
        "email",
        "https://www.googleapis.com/auth/gmail.readonly",
    )

    def refresh(credentials: Credentials, request: object) -> None:
        credentials.token = "new-access-token"
        credentials._refresh_token = "new-refresh-token"
        credentials.expiry = future_expiry
        credentials._granted_scopes = list(granted_scopes)

    monkeypatch.setattr(Credentials, "refresh", refresh)
    service = TokenLifecycleService(
        session_factory,
        token_cipher,
        google_config,
    )

    credentials = service.get_fresh_credentials(user_id)

    with session_factory() as db:
        account = db.scalar(select(OAuthAccount))
    assert credentials.token == "new-access-token"
    assert token_cipher.decrypt(account.encrypted_access_token) == "new-access-token"
    assert token_cipher.decrypt(account.encrypted_refresh_token) == "new-refresh-token"
    assert account.access_token_expires_at.replace(tzinfo=UTC) == future_expiry.replace(
        tzinfo=UTC
    )
    assert account.connection_status == "connected"


def test_invalid_grant_requires_reauthorization(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
    google_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = _save_expired_connection(session_factory, token_cipher)

    def fail_refresh(credentials: Credentials, request: object) -> None:
        raise RefreshError("refresh failed", {"error": "invalid_grant"})

    monkeypatch.setattr(Credentials, "refresh", fail_refresh)
    service = TokenLifecycleService(
        session_factory,
        token_cipher,
        google_config,
    )

    with pytest.raises(TokenLifecycleError, match="reauthorization_required"):
        service.get_fresh_credentials(user_id)

    with session_factory() as db:
        account = db.scalar(select(OAuthAccount))
    assert account.connection_status == "reauthorization_required"


def test_other_refresh_errors_are_explicit_without_invalidating_connection(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
    google_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = _save_expired_connection(session_factory, token_cipher)

    def fail_refresh(credentials: Credentials, request: object) -> None:
        raise RefreshError("refresh failed", {"error": "server_error"})

    monkeypatch.setattr(Credentials, "refresh", fail_refresh)
    service = TokenLifecycleService(
        session_factory,
        token_cipher,
        google_config,
    )

    with pytest.raises(TokenLifecycleError, match="token_refresh_failed"):
        service.get_fresh_credentials(user_id)

    with session_factory() as db:
        account = db.scalar(select(OAuthAccount))
    assert account.connection_status == "connected"


def test_refresh_rejects_unapproved_gmail_scope_and_requires_reauthorization(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
    google_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = _save_expired_connection(session_factory, token_cipher)

    def refresh(credentials: Credentials, request: object) -> None:
        credentials.token = "new-access-token"
        credentials.expiry = datetime(2099, 1, 1)
        credentials._granted_scopes = [
            "openid",
            "email",
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.modify",
        ]

    monkeypatch.setattr(Credentials, "refresh", refresh)
    service = TokenLifecycleService(
        session_factory,
        token_cipher,
        google_config,
    )

    with pytest.raises(TokenLifecycleError, match="reauthorization_required"):
        service.get_fresh_credentials(user_id)

    with session_factory() as db:
        account = db.scalar(select(OAuthAccount))
    assert account.connection_status == "reauthorization_required"
    assert token_cipher.decrypt(account.encrypted_access_token) == "old-access-token"
