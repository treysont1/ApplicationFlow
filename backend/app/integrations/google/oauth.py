import hmac
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token
from google_auth_oauthlib.flow import Flow
from oauthlib.oauth2.rfc6749.errors import OAuth2Error
from requests.exceptions import RequestException

from app.integrations.google.validation import is_valid_email_address

GMAIL_EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
OAUTH_SCOPES = ("openid", GMAIL_EMAIL_SCOPE, GMAIL_READONLY_SCOPE)
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
_SAFE_PROVIDER_ERROR_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_logger = logging.getLogger(__name__)


class GoogleOAuthError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    verified_email: str


@dataclass(frozen=True)
class GoogleOAuthGrant:
    identity: GoogleIdentity
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    access_token_expires_at: datetime | None
    granted_scopes: tuple[str, ...]


def _client_config(config: Mapping[str, object]) -> dict[str, dict[str, str]]:
    return {
        "web": {
            "client_id": str(config["GOOGLE_CLIENT_ID"]),
            "client_secret": str(config["GOOGLE_CLIENT_SECRET"]),
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri": GOOGLE_TOKEN_URI,
        }
    }


def create_google_flow(
    config: Mapping[str, object],
    state: str,
    code_verifier: str,
) -> Flow:
    return Flow.from_client_config(
        _client_config(config),
        scopes=OAUTH_SCOPES,
        state=state,
        redirect_uri=str(config["GOOGLE_REDIRECT_URI"]),
        code_verifier=code_verifier,
        autogenerate_code_verifier=False,
    )


def build_authorization_url(
    config: Mapping[str, object],
    state: str,
    nonce: str,
    code_verifier: str,
    force_consent: bool,
) -> str:
    try:
        flow = create_google_flow(config, state, code_verifier)
        prompt = "consent select_account" if force_consent else "select_account"
        authorization_url, returned_state = flow.authorization_url(
            state=state,
            nonce=nonce,
            access_type="offline",
            prompt=prompt,
            code_challenge_method="S256",
        )
    except (OAuth2Error, TypeError, ValueError) as error:
        raise GoogleOAuthError("oauth_configuration_invalid") from error
    if returned_state != state:
        raise GoogleOAuthError("invalid_authorization_state")
    return authorization_url


def _verify_identity(
    id_token: str | None,
    client_id: str,
    expected_nonce: str,
) -> GoogleIdentity:
    if not id_token:
        raise GoogleOAuthError("missing_identity_token")

    try:
        claims = verify_oauth2_token(id_token, Request(), audience=client_id)
    except (GoogleAuthError, RequestException, ValueError) as error:
        raise GoogleOAuthError("identity_verification_failed") from error

    if not isinstance(claims, Mapping):
        raise GoogleOAuthError("invalid_identity")
    nonce = claims.get("nonce")
    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce, expected_nonce):
        raise GoogleOAuthError("invalid_nonce")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise GoogleOAuthError("invalid_identity")
    if not isinstance(email, str) or not is_valid_email_address(email):
        raise GoogleOAuthError("invalid_identity")
    if claims.get("email_verified") is not True:
        raise GoogleOAuthError("unverified_email")

    return GoogleIdentity(subject=subject, verified_email=email)


def normalize_granted_scopes(granted_scopes: object) -> tuple[str, ...]:
    if isinstance(granted_scopes, str):
        normalized = tuple(dict.fromkeys(granted_scopes.split()))
    elif isinstance(granted_scopes, Sequence) and all(
        isinstance(scope, str) for scope in granted_scopes
    ):
        normalized = tuple(dict.fromkeys(granted_scopes))
    else:
        raise GoogleOAuthError("invalid_granted_scopes")

    if GMAIL_READONLY_SCOPE not in normalized:
        raise GoogleOAuthError("gmail_readonly_scope_required")
    if any(
        scope in {"https://mail.google.com", "https://mail.google.com/"}
        or (
            scope.startswith("https://www.googleapis.com/auth/gmail.")
            and scope != GMAIL_READONLY_SCOPE
        )
        for scope in normalized
    ):
        raise GoogleOAuthError("unapproved_gmail_scope")
    return normalized


def complete_google_authorization(
    config: Mapping[str, object],
    state: str,
    nonce: str,
    code_verifier: str,
    authorization_response: str,
) -> GoogleOAuthGrant:
    try:
        flow = create_google_flow(config, state, code_verifier)
    except (TypeError, ValueError) as error:
        raise GoogleOAuthError("oauth_configuration_invalid") from error
    try:
        flow.fetch_token(authorization_response=authorization_response)
        credentials = flow.credentials
    except OAuth2Error as error:
        provider_error = error.error
        safe_error = (
            provider_error
            if isinstance(provider_error, str)
            and _SAFE_PROVIDER_ERROR_CODE.fullmatch(provider_error)
            else "provider_error"
        )
        _logger.warning(
            "Google OAuth token exchange rejected (%s; %s).",
            safe_error,
            type(error).__name__,
        )
        raise GoogleOAuthError("authorization_exchange_failed") from error
    except (GoogleAuthError, RequestException, ValueError) as error:
        _logger.warning(
            "Google OAuth token exchange failed (%s).",
            type(error).__name__,
        )
        raise GoogleOAuthError("authorization_exchange_failed") from error

    access_token = credentials.token
    if not isinstance(access_token, str) or not access_token:
        raise GoogleOAuthError("missing_access_token")

    identity = _verify_identity(
        credentials.id_token,
        str(config["GOOGLE_CLIENT_ID"]),
        nonce,
    )
    granted_scopes = normalize_granted_scopes(credentials.granted_scopes)
    expiry = credentials.expiry
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    refresh_token = credentials.refresh_token
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise GoogleOAuthError("invalid_token_response")

    return GoogleOAuthGrant(
        identity=identity,
        access_token=access_token,
        refresh_token=refresh_token,
        access_token_expires_at=expiry,
        granted_scopes=granted_scopes,
    )
