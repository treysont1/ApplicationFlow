import hmac
import secrets
import time
import uuid
from collections.abc import Mapping
from urllib.parse import urlencode, urlsplit, urlunsplit

from flask import Blueprint, Response, current_app, jsonify, redirect, request, session
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.config import validate_google_oauth_settings
from app.integrations.google.credentials import build_google_credentials
from app.integrations.google.gmail import GmailAPIError, GmailAdapter
from app.integrations.google.oauth import (
    GoogleOAuthError,
    build_authorization_url,
    complete_google_authorization,
)
from app.models import OAuthAccount
from app.security.tokens import TokenCipher
from app.services.auth import OAuthConnectionError, save_google_connection


auth_blueprint = Blueprint("auth", __name__, url_prefix="/auth")
_OAUTH_SESSION_KEY = "google_oauth_transaction"
_FORCE_CONSENT_SESSION_KEY = "google_oauth_force_consent"
_OAUTH_TRANSACTION_TTL_SECONDS = 600


def _session_factory() -> sessionmaker[Session] | None:
    factory = current_app.extensions.get("db_session_factory")
    return factory if factory is not None else None


def _frontend_redirect(status: str, reason: str | None = None) -> Response:
    frontend_url = str(current_app.config["FRONTEND_URL"])
    try:
        parsed = urlsplit(frontend_url)
        is_valid = (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        is_valid = False
    if not is_valid:
        raise RuntimeError("FRONTEND_URL must be an absolute HTTP or HTTPS URL.")

    query = {"google_oauth": status}
    if reason:
        query["reason"] = reason
    response = redirect(
        urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path or "/", urlencode(query), "")
        )
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


def _configuration_error_response(error: RuntimeError) -> tuple[Response, int]:
    return (
        jsonify(
            {
                "error": "oauth_configuration_invalid",
                "message": str(error),
            }
        ),
        503,
    )


@auth_blueprint.get("/google/start")
def google_start() -> Response | tuple[Response, int]:
    try:
        validate_google_oauth_settings(current_app.config)
        token_cipher = TokenCipher(str(current_app.config["GOOGLE_TOKEN_ENCRYPTION_KEY"]))
    except RuntimeError as error:
        return _configuration_error_response(error)

    session_factory = _session_factory()
    if session_factory is None:
        return (
            jsonify(
                {
                    "error": "database_not_configured",
                    "message": "Configure DATABASE_URL before connecting a Gmail account.",
                }
            ),
            503,
        )

    expected_user_id = session.get("user_id")
    force_consent = bool(session.get(_FORCE_CONSENT_SESSION_KEY, False))
    if expected_user_id is not None:
        try:
            user_uuid = uuid.UUID(expected_user_id)
            with session_factory() as db:
                account = db.scalar(
                    select(OAuthAccount).where(OAuthAccount.user_id == user_uuid)
                )
            force_consent = (
                account is None
                or account.encrypted_refresh_token is None
                or account.connection_status != "connected"
            )
        except (TypeError, ValueError, SQLAlchemyError):
            current_app.logger.error("Unable to read the existing Google account connection.")
            return (
                jsonify(
                    {
                        "error": "database_unavailable",
                        "message": "The existing Google connection could not be checked.",
                    }
                ),
                503,
            )

    state_value = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    try:
        authorization_url = build_authorization_url(
            current_app.config,
            state_value,
            nonce,
            code_verifier,
            force_consent,
        )
    except GoogleOAuthError as error:
        return _configuration_error_response(error)

    session.pop(_FORCE_CONSENT_SESSION_KEY, None)
    session[_OAUTH_SESSION_KEY] = {
        "state": state_value,
        "nonce": nonce,
        "code_verifier": code_verifier,
        "created_at": int(time.time()),
        "user_id": expected_user_id,
    }
    response = redirect(authorization_url)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@auth_blueprint.get("/google/callback")
def google_callback() -> Response:
    transaction = session.get(_OAUTH_SESSION_KEY)
    returned_state = request.args.get("state", "")
    if not isinstance(transaction, Mapping) or not isinstance(
        transaction.get("state"), str
    ):
        return _frontend_redirect("error", "invalid_state")
    if not returned_state or not hmac.compare_digest(
        transaction["state"], returned_state
    ):
        return _frontend_redirect("error", "invalid_state")

    session.pop(_OAUTH_SESSION_KEY, None)
    created_at = transaction.get("created_at")
    if (
        not isinstance(created_at, int)
        or int(time.time()) - created_at < 0
        or int(time.time()) - created_at > _OAUTH_TRANSACTION_TTL_SECONDS
    ):
        return _frontend_redirect("error", "authorization_expired")

    provider_error = request.args.get("error")
    if provider_error:
        reason = "access_denied" if provider_error == "access_denied" else "authorization_failed"
        return _frontend_redirect("error", reason)

    code = request.args.get("code")
    nonce = transaction.get("nonce")
    code_verifier = transaction.get("code_verifier")
    if not code or not isinstance(nonce, str) or not isinstance(code_verifier, str):
        return _frontend_redirect("error", "invalid_callback")

    raw_user_id = transaction.get("user_id")
    try:
        expected_user_id = uuid.UUID(raw_user_id) if raw_user_id is not None else None
    except (ValueError, TypeError):
        return _frontend_redirect("error", "invalid_session")

    try:
        validate_google_oauth_settings(current_app.config)
        token_cipher = TokenCipher(str(current_app.config["GOOGLE_TOKEN_ENCRYPTION_KEY"]))
        grant = complete_google_authorization(
            current_app.config,
            transaction["state"],
            nonce,
            code_verifier,
            request.url,
        )
        session_factory = _session_factory()
        if session_factory is None:
            return _frontend_redirect("error", "database_not_configured")
        credentials = build_google_credentials(
            current_app.config,
            grant.access_token,
            grant.refresh_token,
            grant.access_token_expires_at,
            grant.granted_scopes,
        )
        gmail_email = GmailAdapter(credentials).get_profile_email()
        connection = save_google_connection(
            session_factory,
            token_cipher,
            grant,
            gmail_email,
            expected_user_id,
        )
    except GoogleOAuthError as error:
        return _frontend_redirect("error", error.code)
    except GmailAPIError as error:
        return _frontend_redirect("error", error.code)
    except OAuthConnectionError as error:
        if error.code == "refresh_token_required":
            session[_FORCE_CONSENT_SESSION_KEY] = True
        return _frontend_redirect("error", error.code)
    except RuntimeError:
        current_app.logger.error("Google OAuth configuration or token protection failed.")
        return _frontend_redirect("error", "oauth_configuration_invalid")
    except SQLAlchemyError as error:
        original_error = getattr(error, "orig", None)
        sqlite_error_code = getattr(original_error, "sqlite_errorcode", None)
        sqlite_error_name = getattr(original_error, "sqlite_errorname", None)
        current_app.logger.error(
            "Google OAuth account persistence failed "
            "(exception_type=%s, driver_exception_type=%s, "
            "sqlite_error_code=%s, sqlite_error_name=%s).",
            type(error).__name__,
            type(original_error).__name__ if original_error is not None else "unavailable",
            sqlite_error_code if isinstance(sqlite_error_code, int) else "unavailable",
            sqlite_error_name if isinstance(sqlite_error_name, str) else "unavailable",
        )
        return _frontend_redirect("error", "database_unavailable")

    session.clear()
    session["user_id"] = str(connection.user_id)
    return _frontend_redirect("connected")
