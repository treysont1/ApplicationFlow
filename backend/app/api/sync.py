from collections.abc import Mapping

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from werkzeug.exceptions import BadRequest, UnsupportedMediaType

from app.config import validate_google_oauth_settings
from app.api.session_auth import current_user_id
from app.integrations.mlx import MLXStructuredClassifier
from app.models import OAuthAccount, SyncRun
from app.security.tokens import TokenCipher
from app.services.gmail_sync import (
    GmailSyncError,
    GmailSyncService,
    request_sync_cancellation,
)


sync_blueprint = Blueprint("sync", __name__)
_ALLOWED_REQUEST_FIELDS = {
    "lookback_months",
    "confirm_extended_lookback",
}


def _session_factory() -> sessionmaker[Session] | None:
    factory = current_app.extensions.get("db_session_factory")
    return factory if factory is not None else None


def _error_response(code: str, message: str, status_code: int) -> tuple[Response, int]:
    response = jsonify({"error": code, "message": message})
    response.headers["Cache-Control"] = "no-store"
    return response, status_code


def _no_store_json(payload: dict[str, object]) -> Response:
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


def _sync_error_response(error: GmailSyncError) -> tuple[Response, int]:
    if error.code in {
        "invalid_lookback_months",
        "invalid_lookback_confirmation",
        "extended_lookback_confirmation_required",
    }:
        status_code = 400
    elif error.code == "google_account_not_found":
        status_code = 404
    elif error.code in {
        "reauthorization_required",
        "sync_already_running",
        "sync_run_not_active",
        "sync_not_running",
    }:
        status_code = 409
    else:
        status_code = 500
    return _error_response(error.code, error.code.replace("_", " "), status_code)


def _configured_sync_service() -> GmailSyncService | None:
    session_factory = _session_factory()
    if session_factory is None:
        return None
    validate_google_oauth_settings(current_app.config)
    token_cipher = TokenCipher(
        str(current_app.config["GOOGLE_TOKEN_ENCRYPTION_KEY"])
    )
    classifier = current_app.extensions.get("mlx_classifier")
    if not isinstance(classifier, MLXStructuredClassifier):
        classifier = MLXStructuredClassifier()
        current_app.extensions["mlx_classifier"] = classifier
    return GmailSyncService(
        session_factory,
        token_cipher,
        current_app.config,
        classifier=classifier,
    )


@sync_blueprint.post("/sync")
def start_sync() -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)

    try:
        payload = request.get_json()
    except (BadRequest, UnsupportedMediaType):
        return _error_response(
            "invalid_json",
            "Send a JSON request body.",
            400,
        )
    if not isinstance(payload, Mapping):
        return _error_response(
            "invalid_request",
            "The request body must be a JSON object.",
            400,
        )
    if set(payload) - _ALLOWED_REQUEST_FIELDS:
        return _error_response(
            "invalid_request",
            "The request contains unsupported fields.",
            400,
        )

    try:
        service = _configured_sync_service()
    except RuntimeError:
        current_app.logger.error("Gmail synchronization configuration is invalid.")
        return _error_response(
            "sync_configuration_invalid",
            "Gmail synchronization is not configured.",
            503,
        )
    if service is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before synchronizing Gmail.",
            503,
        )

    try:
        sync_run = service.run_sync(
            user_id,
            lookback_months=payload.get("lookback_months", 6),
            confirm_extended_lookback=payload.get(
                "confirm_extended_lookback",
                False,
            ),
        )
    except GmailSyncError as error:
        return _sync_error_response(error)
    except SQLAlchemyError:
        current_app.logger.error("Gmail synchronization database operation failed.")
        return _error_response(
            "database_unavailable",
            "Gmail synchronization could not access the database.",
            503,
        )
    return _no_store_json({"sync_run": sync_run})


@sync_blueprint.get("/sync/status")
def sync_status() -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    session_factory = _session_factory()
    if session_factory is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before checking synchronization status.",
            503,
        )

    try:
        with session_factory() as db:
            account = db.scalar(
                select(OAuthAccount).where(OAuthAccount.user_id == user_id)
            )
            sync_run = (
                db.get(SyncRun, account.id) if account is not None else None
            )
            result = sync_run.to_public_dict() if sync_run is not None else None
            connection_status = (
                account.connection_status if account is not None else None
            )
    except SQLAlchemyError:
        current_app.logger.error("Gmail synchronization status lookup failed.")
        return _error_response(
            "database_unavailable",
            "Gmail synchronization status could not be loaded.",
            503,
        )
    return _no_store_json(
        {
            "connection_status": connection_status,
            "sync_run": result,
        }
    )


@sync_blueprint.post("/sync/cancel")
def cancel_sync() -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    session_factory = _session_factory()
    if session_factory is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before cancelling Gmail synchronization.",
            503,
        )

    try:
        sync_run = request_sync_cancellation(session_factory, user_id)
    except GmailSyncError as error:
        return _sync_error_response(error)
    except SQLAlchemyError:
        current_app.logger.error("Gmail synchronization cancellation failed.")
        return _error_response(
            "database_unavailable",
            "Gmail synchronization cancellation could not access the database.",
            503,
        )
    return _no_store_json({"sync_run": sync_run})
