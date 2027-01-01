from collections.abc import Callable
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.domain.classification import (
    ClassificationInputError,
    assess_extraction_in_context,
    parse_extraction_result,
    parse_human_correction,
)
from app.integrations.llm import LLMAdapterError, StructuredClassifier
from app.models import Email, EmailClassification, OAuthAccount
from app.services.applications import ApplicationService


class ClassificationWorkflowError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ClassificationService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        classifier: StructuredClassifier | None = None,
        *,
        require_human_review: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._classifier = classifier
        self._require_human_review = require_human_review

    def classify_email(
        self,
        user_id: uuid.UUID,
        email_id: uuid.UUID,
        message_text: str,
        *,
        write_guard: Callable[[Session], None] | None = None,
    ) -> dict[str, object]:
        if not isinstance(message_text, str) or not message_text.strip():
            raise ClassificationWorkflowError("message_content_invalid")
        if self._classifier is None:
            raise ClassificationWorkflowError("classifier_not_configured")

        self._ensure_email_owned(user_id, email_id)
        try:
            raw_result = self._classifier.classify(message_text)
        except LLMAdapterError as error:
            raise ClassificationWorkflowError(
                error.code
                if error.code
                in {
                    "mlx_dependency_missing",
                    "mlx_inference_failed",
                    "mlx_model_load_failed",
                }
                else "classification_provider_unavailable"
            ) from error

        try:
            extraction = parse_extraction_result(raw_result)
        except ClassificationInputError:
            extraction = None
            review_reasons = ("invalid_extraction",)
        else:
            review_reasons = assess_extraction_in_context(
                extraction,
                message_text,
            )

        with self._session_factory.begin() as db:
            if write_guard is not None:
                write_guard(db)
            email = self._owned_email(db, user_id, email_id, lock=True)
            classification = db.scalar(
                select(EmailClassification)
                .where(EmailClassification.email_id == email.id)
                .with_for_update()
            )
            if classification is None:
                classification = EmailClassification(
                    email_id=email.id,
                    ai_result=None,
                    human_correction=None,
                    review_status="review_required",
                    review_reasons=[],
                )
                db.add(classification)

            if extraction is not None:
                classification.ai_result = extraction.to_dict()
            if classification.human_correction is None:
                if self._require_human_review and not review_reasons:
                    review_reasons = ("human_review_required",)
                classification.review_status = (
                    "accepted" if not review_reasons else "review_required"
                )
                classification.review_reasons = list(review_reasons)
            else:
                classification.review_status = "corrected"
                classification.review_reasons = list(review_reasons)
            db.flush()
            ApplicationService.record_classification(
                db,
                user_id,
                email,
                classification,
            )
            result = _public_classification(classification, email)

        return result

    def list_review_required(self, user_id: uuid.UUID) -> list[dict[str, object]]:
        with self._session_factory() as db:
            rows = db.execute(
                select(EmailClassification, Email)
                .join(Email, Email.id == EmailClassification.email_id)
                .join(OAuthAccount, OAuthAccount.id == Email.oauth_account_id)
                .where(
                    OAuthAccount.user_id == user_id,
                    EmailClassification.review_status == "review_required",
                )
                .order_by(Email.received_at, Email.id)
            ).all()
            return [
                _public_classification(classification, email)
                for classification, email in rows
            ]

    def save_correction(
        self,
        user_id: uuid.UUID,
        classification_id: uuid.UUID,
        correction_value: object,
        *,
        confirm_incomplete: bool = False,
    ) -> dict[str, object]:
        try:
            correction = parse_human_correction(
                correction_value,
                allow_incomplete=confirm_incomplete,
            )
        except ClassificationInputError as error:
            raise ClassificationWorkflowError(error.code) from error

        with self._session_factory.begin() as db:
            email_id = db.scalar(
                select(EmailClassification.email_id)
                .join(Email, Email.id == EmailClassification.email_id)
                .join(OAuthAccount, OAuthAccount.id == Email.oauth_account_id)
                .where(
                    EmailClassification.id == classification_id,
                    OAuthAccount.user_id == user_id,
                )
            )
            if email_id is None:
                raise ClassificationWorkflowError("classification_not_found")
            email = self._owned_email(
                db,
                user_id,
                email_id,
                lock=True,
            )
            classification = db.scalar(
                select(EmailClassification)
                .where(EmailClassification.id == classification_id)
                .with_for_update()
            )
            if classification is None:
                raise ClassificationWorkflowError("classification_not_found")
            classification.human_correction = correction.to_dict()
            classification.review_status = "corrected"
            classification.review_reasons = []
            db.flush()
            ApplicationService.record_classification(
                db,
                user_id,
                email,
                classification,
            )
            result = _public_classification(classification, email)
        return result

    def _ensure_email_owned(
        self,
        user_id: uuid.UUID,
        email_id: uuid.UUID,
    ) -> None:
        with self._session_factory() as db:
            self._owned_email(db, user_id, email_id)

    @staticmethod
    def _owned_email(
        db: Session,
        user_id: uuid.UUID,
        email_id: uuid.UUID,
        *,
        lock: bool = False,
    ) -> Email:
        statement = (
            select(Email)
            .join(OAuthAccount, OAuthAccount.id == Email.oauth_account_id)
            .where(
                Email.id == email_id,
                OAuthAccount.user_id == user_id,
            )
        )
        if lock:
            statement = statement.with_for_update()
        email = db.scalar(statement)
        if email is None:
            raise ClassificationWorkflowError("email_not_found")
        return email


def _public_classification(
    classification: EmailClassification,
    email: Email,
) -> dict[str, object]:
    ai_result = classification.ai_result
    human_correction = classification.human_correction
    current_result: dict[str, object] | None = (
        human_correction if human_correction is not None else ai_result
    )
    return {
        "id": str(classification.id),
        "email_id": str(email.id),
        "received_at": email.received_at.isoformat(),
        "ai_result": ai_result,
        "human_correction": human_correction,
        "current_result": current_result,
        "review_status": classification.review_status,
        "review_reasons": list(classification.review_reasons),
    }
