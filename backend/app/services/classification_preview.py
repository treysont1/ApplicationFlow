from collections.abc import Mapping
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.google.gmail import GmailAPIError, GmailAdapter
from app.models import Email, EmailClassification, OAuthAccount
from app.security.tokens import TokenCipher
from app.services.google_tokens import TokenLifecycleError, TokenLifecycleService


class ClassificationPreviewError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ClassificationPreviewService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        token_cipher: TokenCipher,
        google_config: Mapping[str, object],
    ) -> None:
        self._session_factory = session_factory
        self._token_cipher = token_cipher
        self._google_config = google_config

    def get_preview(
        self,
        user_id: uuid.UUID,
        classification_id: uuid.UUID,
    ) -> dict[str, object]:
        with self._session_factory() as db:
            row = db.execute(
                select(Email.gmail_message_id, Email.received_at)
                .join(
                    EmailClassification,
                    EmailClassification.email_id == Email.id,
                )
                .join(OAuthAccount, OAuthAccount.id == Email.oauth_account_id)
                .where(
                    EmailClassification.id == classification_id,
                    EmailClassification.review_status == "review_required",
                    OAuthAccount.user_id == user_id,
                )
            ).one_or_none()
        if row is None:
            raise ClassificationPreviewError("classification_not_found")

        gmail_message_id, received_at = row
        try:
            credentials = TokenLifecycleService(
                self._session_factory,
                self._token_cipher,
                self._google_config,
            ).get_fresh_credentials(user_id)
        except TokenLifecycleError as error:
            raise ClassificationPreviewError(error.code) from error

        try:
            content = GmailAdapter(credentials).get_message_content(
                gmail_message_id
            )
        except GmailAPIError as error:
            if error.code == "gmail_resource_not_found":
                code = "gmail_message_not_found"
            elif error.code == "gmail_authentication_failed":
                code = "reauthorization_required"
            elif error.code == "gmail_permission_denied":
                code = "gmail_permission_denied"
            elif error.code == "gmail_message_content_invalid":
                code = "gmail_message_content_invalid"
            else:
                code = "gmail_preview_unavailable"
            raise ClassificationPreviewError(code) from error

        return {
            "sender": content.sender,
            "subject": content.subject,
            "body_text": content.body_text,
            "received_at": received_at.isoformat(),
        }
