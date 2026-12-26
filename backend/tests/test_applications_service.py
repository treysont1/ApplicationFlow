from collections.abc import Iterator
from datetime import UTC, datetime
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_session_factory
from app.models import (
    Application,
    ApplicationEmailLink,
    ApplicationEvent,
    Email,
    EmailClassification,
    OAuthAccount,
    User,
)
from app.services.applications import ApplicationService, ApplicationWorkflowError
from app.services.classification import ClassificationService


@pytest.fixture
def application_context() -> Iterator[
    tuple[sessionmaker[Session], uuid.UUID, uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    user_id = uuid.uuid4()
    account_id = uuid.uuid4()
    with session_factory.begin() as db:
        user = User(
            id=user_id,
            google_subject="application-service-user",
            verified_email="person@example.com",
        )
        db.add(user)
        db.flush()
        db.add(
            OAuthAccount(
                id=account_id,
                user_id=user_id,
                gmail_email="mailbox@example.com",
                granted_scopes=["https://www.googleapis.com/auth/gmail.readonly"],
                encrypted_access_token=b"encrypted-token",
            )
        )

    yield session_factory, user_id, account_id
    engine.dispose()


def _classification_for_email(
    session_factory: sessionmaker[Session],
    account_id: uuid.UUID,
    received_at: datetime,
) -> tuple[uuid.UUID, uuid.UUID]:
    email_id = uuid.uuid4()
    classification_id = uuid.uuid4()
    with session_factory.begin() as db:
        account_user_id = db.scalar(
            select(OAuthAccount.user_id).where(OAuthAccount.id == account_id)
        )
        assert account_user_id is not None
        db.add(
            Email(
                id=email_id,
                oauth_account_id=account_id,
                user_id=account_user_id,
                gmail_message_id=str(email_id),
                received_at=received_at,
            )
        )
        db.flush()
        db.add(
            EmailClassification(
                id=classification_id,
                email_id=email_id,
                ai_result=None,
                human_correction=None,
                review_status="review_required",
                review_reasons=["human_review_required"],
            )
        )
    return email_id, classification_id


def _correction(
    *,
    company: str = "Example Corp",
    role: str | None = "Software Engineering Intern",
    period: str | None = "Summer 2027",
    event_type: str = "application_received",
) -> dict[str, object]:
    return {
        "is_recruiting_related": True,
        "company": company,
        "role": role,
        "internship_period": period,
        "event_type": event_type,
        "interview_round": None,
    }


def _confirm(
    session_factory: sessionmaker[Session],
    user_id: uuid.UUID,
    classification_id: uuid.UUID,
    correction: dict[str, object],
    *,
    confirm_incomplete: bool = False,
) -> None:
    ClassificationService(session_factory).save_correction(
        user_id,
        classification_id,
        correction,
        confirm_incomplete=confirm_incomplete,
    )


def test_confirmed_emails_group_by_exact_normalized_identity(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    first_email_id, first_classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    second_email_id, second_classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 2, tzinfo=UTC),
    )

    _confirm(
        session_factory,
        user_id,
        first_classification_id,
        _correction(),
    )
    _confirm(
        session_factory,
        user_id,
        second_classification_id,
        _correction(
            company=" example   corp ",
            role=" software engineering intern ",
            period="SUMMER 2027",
            event_type="under_review",
        ),
    )

    with session_factory() as db:
        applications = db.scalars(select(Application)).all()
        links = db.scalars(select(ApplicationEmailLink)).all()
        events = db.scalars(select(ApplicationEvent)).all()
    assert len(applications) == 1
    assert {link.email_id for link in links} == {first_email_id, second_email_id}
    assert len(events) == 2
    public = ApplicationService(session_factory).get_application(
        user_id,
        applications[0].id,
    )
    assert public["current_status"] == "under_review"


def test_confirmed_incomplete_emails_create_separate_provisional_applications(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    classification_ids = [
        _classification_for_email(
            session_factory,
            account_id,
            datetime(2026, 12, day, tzinfo=UTC),
        )[1]
        for day in (1, 2)
    ]

    for classification_id in classification_ids:
        _confirm(
            session_factory,
            user_id,
            classification_id,
            _correction(role=None),
            confirm_incomplete=True,
        )

    with session_factory() as db:
        applications = db.scalars(select(Application)).all()
    assert len(applications) == 2
    assert all(application.is_incomplete for application in applications)
    assert len(ApplicationService(session_factory).list_applications(user_id)) == 2


def test_merge_then_split_moves_email_links_and_event_history(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    first_email_id, first_classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    second_email_id, second_classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 2, tzinfo=UTC),
    )
    _confirm(
        session_factory,
        user_id,
        first_classification_id,
        _correction(role="Software Engineering Intern"),
    )
    _confirm(
        session_factory,
        user_id,
        second_classification_id,
        _correction(role="Data Engineering Intern"),
    )
    with session_factory() as db:
        applications = db.scalars(select(Application).order_by(Application.role)).all()
    source_id, target_id = applications[0].id, applications[1].id

    service = ApplicationService(session_factory)
    merged = service.merge_applications(user_id, target_id, source_id)

    assert {item["id"] for item in merged["emails"]} == {
        str(first_email_id),
        str(second_email_id),
    }
    assert len(merged["events"]) == 2
    with pytest.raises(ApplicationWorkflowError, match="application_not_found"):
        service.get_application(user_id, source_id)

    split = service.split_application(
        user_id,
        target_id,
        "Example Corp",
        "Data Engineering Intern",
        "Summer 2027",
        [second_email_id],
        [],
    )

    assert split["role"] == "Data Engineering Intern"
    assert [item["id"] for item in split["emails"]] == [str(second_email_id)]
    remaining = service.get_application(user_id, target_id)
    assert [item["id"] for item in remaining["emails"]] == [str(first_email_id)]


def test_shared_email_split_links_the_same_email_to_another_application(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    email_id, classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    _confirm(session_factory, user_id, classification_id, _correction())
    with session_factory() as db:
        source_id = db.scalar(select(Application.id))
    assert source_id is not None

    new_application = ApplicationService(session_factory).split_application(
        user_id,
        source_id,
        "Example Corp",
        "Data Science Intern",
        "Summer 2027",
        [],
        [email_id],
    )

    assert [item["id"] for item in new_application["emails"]] == [str(email_id)]
    assert len(new_application["events"]) == 1
    with session_factory() as db:
        assert db.scalar(
            select(ApplicationEmailLink).where(
                ApplicationEmailLink.application_id == source_id,
                ApplicationEmailLink.email_id == email_id,
            )
        ) is not None
        assert db.scalar(
            select(ApplicationEmailLink).where(
                ApplicationEmailLink.application_id
                == uuid.UUID(str(new_application["id"])),
                ApplicationEmailLink.email_id == email_id,
            )
        ) is not None


def test_split_deletes_source_when_its_last_email_and_event_move(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    email_id, classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    _confirm(session_factory, user_id, classification_id, _correction())
    with session_factory() as db:
        source_id = db.scalar(select(Application.id))
    assert source_id is not None

    split = ApplicationService(session_factory).split_application(
        user_id,
        source_id,
        "Example Corp",
        "Data Science Intern",
        "Summer 2027",
        [email_id],
        [],
    )

    assert [item["id"] for item in split["emails"]] == [str(email_id)]
    with pytest.raises(ApplicationWorkflowError, match="application_not_found"):
        ApplicationService(session_factory).get_application(user_id, source_id)


def test_split_treats_whitespace_role_and_period_as_missing(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    email_id, classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    _confirm(session_factory, user_id, classification_id, _correction())
    with session_factory() as db:
        source_id = db.scalar(select(Application.id))
    assert source_id is not None

    split = ApplicationService(session_factory).split_application(
        user_id,
        source_id,
        "Example Corp",
        "   ",
        "   ",
        [email_id],
        [],
    )

    assert split["role"] is None
    assert split["internship_period"] is None
    assert split["is_incomplete"] is True


def test_merge_flags_duplicate_events_from_a_shared_source_email(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    email_id, classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    _confirm(session_factory, user_id, classification_id, _correction())
    with session_factory() as db:
        source_id = db.scalar(select(Application.id))
    assert source_id is not None

    service = ApplicationService(session_factory)
    split = service.split_application(
        user_id,
        source_id,
        "Example Corp",
        "Data Science Intern",
        "Summer 2027",
        [],
        [email_id],
    )

    merged = service.merge_applications(
        user_id,
        source_id,
        uuid.UUID(str(split["id"])),
    )

    assert len(merged["events"]) == 2
    assert "duplicate_source_email_events" in merged["data_quality_issues"]
    with session_factory() as db:
        links = db.scalars(
            select(ApplicationEmailLink).where(
                ApplicationEmailLink.application_id == source_id
            )
        ).all()
    assert len(links) == 1


def test_event_correction_and_retraction_preserve_prior_event_rows(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    _email_id, classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    _confirm(session_factory, user_id, classification_id, _correction())
    with session_factory() as db:
        application_id = db.scalar(select(Application.id))
        event_id = db.scalar(select(ApplicationEvent.id))
    assert application_id is not None
    assert event_id is not None

    service = ApplicationService(session_factory)
    corrected = service.correct_event(
        user_id,
        application_id,
        event_id,
        "under_review",
        None,
        datetime(2026, 12, 3, tzinfo=UTC),
        retract=False,
    )
    correction_event = next(
        event for event in corrected["events"] if event["supersedes_event_id"]
    )
    assert correction_event["event_type"] == "under_review"
    assert correction_event["is_superseded"] is False
    assert corrected["current_status"] == "under_review"

    retracted = service.correct_event(
        user_id,
        application_id,
        uuid.UUID(correction_event["id"]),
        None,
        None,
        None,
        retract=True,
    )
    assert retracted["current_status"] is None
    assert sum(event["event_action"] == "retract" for event in retracted["events"]) == 1


def test_application_list_suggests_fuzzy_duplicates_without_merging(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    identities = [
        ("Example Technology", "Software Engineering Intern", "Summer 2027"),
        ("Example Technologies", "Software Engineer Intern", "Summer 2027"),
    ]
    for day, (company, role, period) in enumerate(identities, 1):
        _email_id, classification_id = _classification_for_email(
            session_factory,
            account_id,
            datetime(2026, 12, day, tzinfo=UTC),
        )
        _confirm(
            session_factory,
            user_id,
            classification_id,
            _correction(company=company, role=role, period=period),
        )

    applications = ApplicationService(session_factory).list_applications(user_id)

    assert len(applications) == 2
    assert all(len(item["possible_matches"]) == 1 for item in applications)
    assert all(
        item["possible_matches"][0]["similarity"] >= 0.85
        for item in applications
    )


def test_event_classification_is_idempotent_on_reprocessing(
    application_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, account_id = application_context
    email_id, classification_id = _classification_for_email(
        session_factory,
        account_id,
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    _confirm(session_factory, user_id, classification_id, _correction())
    with session_factory.begin() as db:
        email = db.get(Email, email_id)
        classification = db.get(EmailClassification, classification_id)
        assert email is not None
        assert classification is not None
        ApplicationService.record_classification(
            db,
            user_id,
            email,
            classification,
        )

    with session_factory() as db:
        assert len(db.scalars(select(Application)).all()) == 1
        assert len(db.scalars(select(ApplicationEvent)).all()) == 1
        assert len(db.scalars(select(ApplicationEmailLink)).all()) == 1
