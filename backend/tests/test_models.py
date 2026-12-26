from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import Base, create_database_engine
from app.models import (
    Application,
    ApplicationEmailLink,
    ApplicationEvent,
    Company,
    Email,
    EmailClassification,
    OAuthAccount,
    User,
)


@pytest.fixture
def db_session() -> Iterator[Session]:
    engine = create_database_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    engine.dispose()


def test_sqlite_engine_enables_foreign_key_constraints(db_session: Session) -> None:
    assert (
        db_session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar_one()
        == 1
    )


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
            user_id=account.user_id,
            gmail_message_id="message-id",
            received_at=received_at,
        )
    )
    db_session.flush()
    db_session.add(
        Email(
            oauth_account_id=account.id,
            user_id=account.user_id,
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
        "user_id",
        "gmail_message_id",
        "received_at",
        "created_at",
    }


@pytest.mark.parametrize("association_type", ["link", "event"])
def test_email_associations_cannot_cross_user_ownership(
    db_session: Session,
    association_type: str,
) -> None:
    application_user = _create_user(db_session, "application-owner")
    _create_account(db_session, application_user)
    email_owner = _create_user(db_session, "email-owner")
    email_account = _create_account(db_session, email_owner)
    company = Company(
        user_id=application_user.id,
        name="Example Corp",
        normalized_name="example corp",
    )
    db_session.add(company)
    db_session.flush()
    application = Application(
        user_id=application_user.id,
        company_id=company.id,
        role="Software Engineering Intern",
        role_normalized="software engineering intern",
        internship_period="Summer 2027",
        internship_period_normalized="summer 2027",
    )
    email = Email(
        oauth_account_id=email_account.id,
        user_id=email_owner.id,
        gmail_message_id="private-message",
        received_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    db_session.add_all([application, email])
    db_session.flush()
    if association_type == "link":
        association = ApplicationEmailLink(
            application_id=application.id,
            email_id=email.id,
            user_id=application_user.id,
            link_origin="manual",
        )
    else:
        association = ApplicationEvent(
            application_id=application.id,
            user_id=application_user.id,
            email_id=email.id,
            event_type="application_received",
            occurred_at=email.received_at,
        )
    db_session.add(association)

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_event_cannot_supersede_an_event_from_another_application(
    db_session: Session,
) -> None:
    user = _create_user(db_session)
    account = _create_account(db_session, user)
    company = Company(
        user_id=user.id,
        name="Example Corp",
        normalized_name="example corp",
    )
    db_session.add(company)
    db_session.flush()
    original_application = Application(
        user_id=user.id,
        company_id=company.id,
        role=None,
        role_normalized=None,
        internship_period=None,
        internship_period_normalized=None,
    )
    other_application = Application(
        user_id=user.id,
        company_id=company.id,
        role=None,
        role_normalized=None,
        internship_period=None,
        internship_period_normalized=None,
    )
    email = Email(
        oauth_account_id=account.id,
        user_id=user.id,
        gmail_message_id="application-event-message",
        received_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    db_session.add_all([original_application, other_application, email])
    db_session.flush()
    original_event = ApplicationEvent(
        application_id=original_application.id,
        user_id=user.id,
        email_id=email.id,
        event_type="application_received",
        occurred_at=email.received_at,
    )
    db_session.add(original_event)
    db_session.flush()
    db_session.add(
        ApplicationEvent(
            application_id=other_application.id,
            user_id=user.id,
            email_id=email.id,
            event_type=None,
            occurred_at=None,
            event_action="retract",
            supersedes_event_id=original_event.id,
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_email_can_have_only_one_classification(db_session: Session) -> None:
    account = _create_account(db_session, _create_user(db_session))
    email = Email(
        oauth_account_id=account.id,
        user_id=account.user_id,
        gmail_message_id="classified-message",
        received_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    db_session.add(email)
    db_session.flush()
    db_session.add_all(
        [
            EmailClassification(
                email_id=email.id,
                ai_result={"event_type": "application_received"},
                review_status="accepted",
                review_reasons=[],
            ),
            EmailClassification(
                email_id=email.id,
                review_status="review_required",
                review_reasons=["role_missing"],
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


@pytest.mark.parametrize(
    ("review_status", "ai_result", "human_correction"),
    [
        ("accepted", None, None),
        ("review_required", None, {"event_type": "application_received"}),
        ("corrected", {"event_type": "application_received"}, None),
    ],
)
def test_classification_review_status_requires_matching_result_fields(
    db_session: Session,
    review_status: str,
    ai_result: dict[str, object] | None,
    human_correction: dict[str, object] | None,
) -> None:
    account = _create_account(db_session, _create_user(db_session))
    email = Email(
        oauth_account_id=account.id,
        user_id=account.user_id,
        gmail_message_id="review-state-message",
        received_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    db_session.add(email)
    db_session.flush()
    db_session.add(
        EmailClassification(
            email_id=email.id,
            ai_result=ai_result,
            human_correction=human_correction,
            review_status=review_status,
            review_reasons=[],
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()
