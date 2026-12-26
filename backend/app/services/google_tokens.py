import uuid
from collections.abc import Mapping
from datetime import datetime, timezone

from google.auth.credentials import TokenState
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from requests.exceptions import RequestException
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.google.credentials import build_google_credentials
from app.integrations.google.oauth import GoogleOAuthError, normalize_granted_scopes
from app.models import OAuthAccount
from app.security.tokens import TokenCipher, TokenDecryptionError


class TokenLifecycleError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _is_invalid_grant(error: RefreshError) -> bool:
    return any(
        isinstance(argument, Mapping) and argument.get("error") == "invalid_grant"
        for argument in error.args
    )


def _utc_expiry(expiry: datetime | None) -> datetime | None:
    if expiry is None:
        return None
    if expiry.tzinfo is None:
        return expiry.replace(tzinfo=timezone.utc)
    return expiry.astimezone(timezone.utc)


class TokenLifecycleService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        token_cipher: TokenCipher,
        google_config: Mapping[str, object],
    ) -> None:
        self._session_factory = session_factory
        self._token_cipher = token_cipher
        self._google_config = google_config

    def get_fresh_credentials(self, user_id: uuid.UUID) -> Credentials:
        credentials: Credentials | None = None
        failure_code: str | None = None

        with self._session_factory.begin() as db:
            account = db.scalar(
                select(OAuthAccount)
                .where(OAuthAccount.user_id == user_id)
                .with_for_update()
            )
            if account is None:
                failure_code = "google_account_not_found"
            elif account.connection_status != "connected":
                failure_code = "reauthorization_required"
            else:
                try:
                    scopes = normalize_granted_scopes(account.granted_scopes)
                    access_token = self._token_cipher.decrypt(
                        account.encrypted_access_token
                    )
                    refresh_token = (
                        self._token_cipher.decrypt(account.encrypted_refresh_token)
                        if account.encrypted_refresh_token is not None
                        else None
                    )
                except (GoogleOAuthError, TokenDecryptionError):
                    account.connection_status = "reauthorization_required"
                    failure_code = "reauthorization_required"
                else:
                    credentials = build_google_credentials(
                        self._google_config,
                        access_token,
                        refresh_token,
                        _utc_expiry(account.access_token_expires_at),
                        scopes,
                    )
                    if credentials.token_state != TokenState.FRESH:
                        if not credentials.refresh_token:
                            account.connection_status = "reauthorization_required"
                            failure_code = "reauthorization_required"
                        else:
                            try:
                                credentials.refresh(Request())
                                scopes = normalize_granted_scopes(
                                    credentials.granted_scopes
                                )
                                refreshed_access_token = credentials.token
                                if not isinstance(
                                    refreshed_access_token, str
                                ) or not refreshed_access_token:
                                    raise TokenLifecycleError(
                                        "token_refresh_failed"
                                    )
                            except GoogleOAuthError:
                                account.connection_status = "reauthorization_required"
                                failure_code = "reauthorization_required"
                            except TokenLifecycleError as error:
                                failure_code = error.code
                            except RefreshError as error:
                                if _is_invalid_grant(error):
                                    account.connection_status = (
                                        "reauthorization_required"
                                    )
                                    failure_code = "reauthorization_required"
                                else:
                                    failure_code = "token_refresh_failed"
                            except (GoogleAuthError, RequestException, ValueError):
                                failure_code = "token_refresh_failed"
                            else:
                                rotated_refresh_token = credentials.refresh_token
                                account.granted_scopes = list(scopes)
                                account.encrypted_access_token = self._token_cipher.encrypt(
                                    refreshed_access_token
                                )
                                if rotated_refresh_token:
                                    account.encrypted_refresh_token = (
                                        self._token_cipher.encrypt(
                                            rotated_refresh_token
                                        )
                                    )
                                account.access_token_expires_at = _utc_expiry(
                                    credentials.expiry
                                )

        if failure_code is not None:
            raise TokenLifecycleError(failure_code)
        if credentials is None:
            raise TokenLifecycleError("token_refresh_failed")
        return credentials
