from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_session_factory
from app.integrations.google.oauth import GoogleIdentity, GoogleOAuthGrant
from app.models import OAuthAccount, User
from app.security.tokens import TokenCipher
from app.services.auth import OAuthConnectionError, save_google_connection


@pytest.fixture
def session_factory() -> Iterator[sessionmaker[Session]]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    yield create_session_factory(engine)
    engine.dispose()


@pytest.fixture
def token_cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode("ascii"))


def _grant(refresh_token: str | None = "refresh-token") -> GoogleOAuthGrant:
    return GoogleOAuthGrant(
        identity=GoogleIdentity(
            subject="google-subject",
            verified_email="oidc-email@example.com",
        ),
        access_token="access-token",
        refresh_token=refresh_token,
        access_token_expires_at=datetime(2026, 12, 22, tzinfo=UTC),
        granted_scopes=("openid", "email", "https://www.googleapis.com/auth/gmail.readonly"),
    )


def test_save_google_connection_persists_encrypted_tokens_and_separate_emails(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
) -> None:
    result = save_google_connection(
        session_factory,
        token_cipher,
        _grant(),
        "gmail-profile@example.com",
        None,
    )

    with session_factory() as db:
        user = db.scalar(select(User).where(User.google_subject == "google-subject"))
        account = db.scalar(select(OAuthAccount).where(OAuthAccount.user_id == user.id))

    assert result.account["gmail_email"] == "gmail-profile@example.com"
    assert user.verified_email == "oidc-email@example.com"
    assert token_cipher.decrypt(account.encrypted_access_token) == "access-token"
    assert token_cipher.decrypt(account.encrypted_refresh_token) == "refresh-token"
    assert account.encrypted_access_token != b"access-token"
    assert account.encrypted_refresh_token != b"refresh-token"


def test_initial_connection_requires_a_refresh_token_and_rolls_back(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
) -> None:
    with pytest.raises(OAuthConnectionError, match="refresh_token_required"):
        save_google_connection(
            session_factory,
            token_cipher,
            _grant(None),
            "gmail-profile@example.com",
            None,
        )

    with session_factory() as db:
        assert db.scalar(select(User)) is None
        assert db.scalar(select(OAuthAccount)) is None


def test_reconnection_preserves_existing_refresh_token_when_google_omits_it(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
) -> None:
    initial = save_google_connection(
        session_factory,
        token_cipher,
        _grant(),
        "gmail-profile@example.com",
        None,
    )

    save_google_connection(
        session_factory,
        token_cipher,
        _grant(None),
        "gmail-profile@example.com",
        initial.user_id,
    )

    with session_factory() as db:
        account = db.scalar(select(OAuthAccount))

    assert token_cipher.decrypt(account.encrypted_refresh_token) == "refresh-token"
