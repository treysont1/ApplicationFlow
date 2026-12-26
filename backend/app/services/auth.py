import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.google.oauth import GoogleOAuthGrant
from app.models import OAuthAccount, User
from app.security.tokens import TokenCipher


class OAuthConnectionError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SavedGoogleConnection:
    user_id: uuid.UUID
    account: dict[str, object]


def save_google_connection(
    session_factory: sessionmaker[Session],
    token_cipher: TokenCipher,
    grant: GoogleOAuthGrant,
    gmail_email: str,
    expected_user_id: uuid.UUID | None,
) -> SavedGoogleConnection:
    try:
        with session_factory() as db:
            with db.begin():
                user = db.scalar(
                    select(User).where(User.google_subject == grant.identity.subject)
                )
                if expected_user_id is not None and (
                    user is None or user.id != expected_user_id
                ):
                    raise OAuthConnectionError("signed_in_identity_mismatch")

                if user is None:
                    user = User(
                        google_subject=grant.identity.subject,
                        verified_email=grant.identity.verified_email,
                    )
                    db.add(user)
                    db.flush()
                else:
                    user.verified_email = grant.identity.verified_email

                account = db.scalar(
                    select(OAuthAccount).where(OAuthAccount.user_id == user.id)
                )
                if account is None:
                    if not grant.refresh_token:
                        raise OAuthConnectionError("refresh_token_required")
                    account = OAuthAccount(
                        user_id=user.id,
                        gmail_email=gmail_email,
                        granted_scopes=list(grant.granted_scopes),
                        encrypted_access_token=token_cipher.encrypt(grant.access_token),
                        encrypted_refresh_token=token_cipher.encrypt(grant.refresh_token),
                        access_token_expires_at=grant.access_token_expires_at,
                        connection_status="connected",
                    )
                    db.add(account)
                else:
                    account.gmail_email = gmail_email
                    account.granted_scopes = list(grant.granted_scopes)
                    account.encrypted_access_token = token_cipher.encrypt(grant.access_token)
                    if grant.refresh_token:
                        account.encrypted_refresh_token = token_cipher.encrypt(
                            grant.refresh_token
                        )
                    elif account.encrypted_refresh_token is None:
                        raise OAuthConnectionError("refresh_token_required")
                    account.access_token_expires_at = grant.access_token_expires_at
                    account.connection_status = "connected"

                db.flush()
                return SavedGoogleConnection(
                    user_id=user.id,
                    account=account.to_public_dict(),
                )
    except IntegrityError as error:
        raise OAuthConnectionError("account_conflict") from error
