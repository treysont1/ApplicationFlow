from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_session_factory
from app.integrations.llm import LLMAdapterError
from app.models import Email, EmailClassification, OAuthAccount, User
from app.services.classification import (
    ClassificationService,
    ClassificationWorkflowError,
)


@pytest.fixture
def classification_context() -> Iterator[
    tuple[sessionmaker[Session], uuid.UUID, uuid.UUID]
]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    user_id = uuid.uuid4()
    email_id = uuid.uuid4()

    with session_factory.begin() as db:
        user = User(
            id=user_id,
            google_subject="classification-user",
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
        db.add(
            Email(
                id=email_id,
                oauth_account_id=account.id,
                user_id=account.user_id,
                gmail_message_id="gmail-message",
                received_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
        )

    yield session_factory, user_id, email_id
    engine.dispose()


class FakeClassifier:
    def __init__(self, results: Sequence[object]) -> None:
        self.results = list(results)
        self.message_texts: list[str] = []

    def classify(self, message_text: str) -> object:
        self.message_texts.append(message_text)
        return self.results.pop(0)


class FailingClassifier:
    def classify(self, message_text: str) -> object:
        raise LLMAdapterError("provider_timeout")


def _extraction(**overrides: object) -> dict[str, object]:
    result: dict[str, object] = {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
        "confidence": 0.91,
    }
    result.update(overrides)
    return result


def _correction() -> dict[str, object]:
    return {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
    }


def test_classifies_transient_text_and_persists_normalized_result(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    classifier = FakeClassifier([_extraction(company=" Example Corp ")])
    service = ClassificationService(session_factory, classifier)

    result = service.classify_email(user_id, email_id, "Transient test message")

    assert classifier.message_texts == ["Transient test message"]
    assert result["review_status"] == "accepted"
    ai_result = result["ai_result"]
    assert isinstance(ai_result, dict)
    assert ai_result["company"] == "Example Corp"
    assert result["current_result"] == result["ai_result"]
    assert result["human_correction"] is None


def test_conflicting_periods_require_review_despite_high_model_confidence(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    classifier = FakeClassifier(
        [_extraction(internship_period="Fall 2030", confidence=0.95)]
    )
    service = ClassificationService(session_factory, classifier)

    result = service.classify_email(
        user_id,
        email_id,
        (
            '{"body":"Your profile lists Summer 2030, but this invitation '
            'is for Fall 2030."}'
        ),
    )

    assert result["review_status"] == "review_required"
    assert result["review_reasons"] == ["conflicting_internship_periods"]
    assert result["ai_result"]["internship_period"] == "Fall 2030"


@pytest.mark.parametrize(
    "result",
    [
        _extraction(),
        _extraction(
            is_recruiting_related=False,
            company=None,
            role=None,
            internship_period=None,
            event_type=None,
            interview_round=None,
        ),
    ],
)
def test_can_require_human_review_for_every_valid_model_result(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
    result: dict[str, object],
) -> None:
    session_factory, user_id, email_id = classification_context
    service = ClassificationService(
        session_factory,
        FakeClassifier([result]),
        require_human_review=True,
    )

    classification = service.classify_email(
        user_id,
        email_id,
        "Transient test message",
    )

    assert classification["review_status"] == "review_required"
    assert classification["review_reasons"] == ["human_review_required"]


def test_write_guard_can_fence_classification_after_model_inference(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    classifier = FakeClassifier([_extraction()])
    service = ClassificationService(session_factory, classifier)

    def reject_write(_: Session) -> None:
        raise ClassificationWorkflowError("sync_run_not_active")

    with pytest.raises(
        ClassificationWorkflowError,
        match="sync_run_not_active",
    ):
        service.classify_email(
            user_id,
            email_id,
            "Transient test message",
            write_guard=reject_write,
        )

    with session_factory() as db:
        classifications = db.scalars(select(EmailClassification)).all()
    assert classifier.message_texts == ["Transient test message"]
    assert classifications == []


def test_malformed_output_is_queued_without_persisting_provider_payload(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    raw_output = {"message_body": "must not persist"}
    service = ClassificationService(session_factory, FakeClassifier([raw_output]))

    result = service.classify_email(user_id, email_id, "Transient test message")

    assert result["review_status"] == "review_required"
    assert result["review_reasons"] == ["invalid_extraction"]
    assert result["ai_result"] is None
    assert "message_body" not in str(result)


def test_malformed_reprocessing_does_not_replace_last_valid_result(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    classifier = FakeClassifier(
        [_extraction(), {"raw_provider_response": "must not persist"}]
    )
    service = ClassificationService(session_factory, classifier)

    first = service.classify_email(user_id, email_id, "First transient text")
    result = service.classify_email(user_id, email_id, "Second transient text")

    assert first["review_status"] == "accepted"
    assert result["review_status"] == "review_required"
    assert result["review_reasons"] == ["invalid_extraction"]
    assert result["ai_result"] == first["ai_result"]
    assert "raw_provider_response" not in str(result)


def test_human_correction_survives_reprocessing_without_duplicate_record(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    first = _extraction(role=None)
    reprocessed = _extraction(role="Updated AI role")
    classifier = FakeClassifier([first, reprocessed])
    service = ClassificationService(session_factory, classifier)

    queued = service.classify_email(user_id, email_id, "First transient text")
    correction = service.save_correction(
        user_id,
        uuid.UUID(str(queued["id"])),
        _correction(),
    )
    result = service.classify_email(user_id, email_id, "Reprocessed text")

    assert correction["review_status"] == "corrected"
    assert result["review_status"] == "corrected"
    ai_result = result["ai_result"]
    assert isinstance(ai_result, dict)
    assert ai_result["role"] == "Updated AI role"
    assert result["human_correction"] == _correction()
    assert result["current_result"] == _correction()
    assert service.list_review_required(user_id) == []

    with session_factory() as db:
        rows = db.scalars(select(EmailClassification)).all()
    assert len(rows) == 1


def test_review_queue_is_limited_to_the_signed_in_user(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    service = ClassificationService(
        session_factory,
        FakeClassifier([_extraction(internship_period=None)]),
    )

    result = service.classify_email(user_id, email_id, "Transient test message")

    assert [item["id"] for item in service.list_review_required(user_id)] == [
        result["id"]
    ]
    assert service.list_review_required(uuid.uuid4()) == []


def test_classification_refuses_to_send_another_users_email_to_adapter(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, _, email_id = classification_context
    classifier = FakeClassifier([_extraction()])
    service = ClassificationService(session_factory, classifier)

    with pytest.raises(ClassificationWorkflowError, match="email_not_found"):
        service.classify_email(uuid.uuid4(), email_id, "Private transient text")

    assert classifier.message_texts == []


def test_provider_failure_is_explicit_and_does_not_persist_success(
    classification_context: tuple[sessionmaker[Session], uuid.UUID, uuid.UUID],
) -> None:
    session_factory, user_id, email_id = classification_context
    service = ClassificationService(session_factory, FailingClassifier())

    with pytest.raises(
        ClassificationWorkflowError,
        match="classification_provider_unavailable",
    ):
        service.classify_email(user_id, email_id, "Transient test message")

    with session_factory() as db:
        records = db.scalars(select(EmailClassification)).all()
    assert records == []
