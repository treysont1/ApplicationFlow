import hmac
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google.oauth2.id_token import verify_oauth2_token
from googleapiclient.discovery import build
from googleapiclient.errors import Error as GoogleApiError
from google_auth_oauthlib.flow import Flow
from httplib2 import HttpLib2Error
from oauthlib.oauth2.rfc6749.errors import OAuth2Error
from requests.exceptions import RequestException


GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
OAUTH_SCOPES = ("openid", "email", GMAIL_READONLY_SCOPE)
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"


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
    gmail_email: str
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
    if not isinstance(email, str) or not _is_valid_email(email):
        raise GoogleOAuthError("invalid_identity")
    if claims.get("email_verified") is not True:
        raise GoogleOAuthError("unverified_email")

    return GoogleIdentity(subject=subject, verified_email=email)


def _is_valid_email(value: str) -> bool:
    if len(value) > 320 or value.count("@") != 1 or not value.isprintable():
        return False
    local_part, domain = value.split("@")
    return bool(local_part and domain) and not any(
        character.isspace() for character in value
    )


def _normalize_scopes(granted_scopes: object) -> tuple[str, ...]:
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
    return normalized


def _gmail_profile_email(credentials: Credentials) -> str:
    try:
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        profile = service.users().getProfile(
            userId="me",
            fields="emailAddress",
        ).execute()
    except (
        GoogleApiError,
        GoogleAuthError,
        HttpLib2Error,
        RequestException,
        ValueError,
    ) as error:
        raise GoogleOAuthError("gmail_profile_unavailable") from error

    email = profile.get("emailAddress") if isinstance(profile, Mapping) else None
    if not isinstance(email, str) or not _is_valid_email(email):
        raise GoogleOAuthError("invalid_gmail_profile")
    return email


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
    except (GoogleAuthError, OAuth2Error, RequestException, ValueError) as error:
        raise GoogleOAuthError("authorization_exchange_failed") from error

    access_token = credentials.token
    if not isinstance(access_token, str) or not access_token:
        raise GoogleOAuthError("missing_access_token")

    identity = _verify_identity(
        credentials.id_token,
        str(config["GOOGLE_CLIENT_ID"]),
        nonce,
    )
    granted_scopes = _normalize_scopes(credentials.granted_scopes)
    gmail_email = _gmail_profile_email(credentials)
    expiry = credentials.expiry
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    refresh_token = credentials.refresh_token
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise GoogleOAuthError("invalid_token_response")

    return GoogleOAuthGrant(
        identity=identity,
        gmail_email=gmail_email,
        access_token=access_token,
        refresh_token=refresh_token,
        access_token_expires_at=expiry,
        granted_scopes=granted_scopes,
    )
