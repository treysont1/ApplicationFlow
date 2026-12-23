from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Email, OAuthAccount, User


@pytest.fixture
def db_session() -> Iterator[Session]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    engine.dispose()


def _create_user(db_session: Session, subject: str = "google-subject") -> User:
    user = User(google_subject=subject, verified_email="person@example.com")
    db_session.add(user)
    db_session.flush()
    return user


def _create_account(db_session: Session, user: User) -> OAuthAccount:
    account = OAuthAccount(
        user_id=user.id,
        gmail_email="person@example.com",
        granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
        encrypted_access_token=b"encrypted-access-token",
    )
    db_session.add(account)
    db_session.flush()
    return account


def test_user_cannot_have_more_than_one_oauth_account(db_session: Session) -> None:
    user = _create_user(db_session)
    _create_account(db_session, user)
    db_session.add(
        OAuthAccount(
            user_id=user.id,
            gmail_email="another@example.com",
            granted_scopes=[],
            encrypted_access_token=b"encrypted-token",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_email_is_unique_per_oauth_account_and_gmail_message(db_session: Session) -> None:
    account = _create_account(db_session, _create_user(db_session))
    received_at = datetime(2026, 6, 1, tzinfo=UTC)
    db_session.add(
        Email(
            oauth_account_id=account.id,
            gmail_message_id="message-id",
            received_at=received_at,
        )
    )
    db_session.flush()
    db_session.add(
        Email(
            oauth_account_id=account.id,
            gmail_message_id="message-id",
            received_at=received_at,
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_email_model_contains_only_agreed_message_metadata() -> None:
    assert set(Email.__table__.columns.keys()) == {
        "id",
        "oauth_account_id",
        "gmail_message_id",
        "received_at",
        "created_at",
    }
