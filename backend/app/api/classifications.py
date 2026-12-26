from collections.abc import Mapping
import uuid

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from werkzeug.exceptions import BadRequest, UnsupportedMediaType

from app.api.session_auth import current_user_id
from app.config import validate_google_oauth_settings
from app.security.tokens import TokenCipher
from app.services.classification import (
    ClassificationService,
    ClassificationWorkflowError,
)
from app.services.classification_preview import (
    ClassificationPreviewError,
    ClassificationPreviewService,
)


classifications_blueprint = Blueprint("classifications", __name__)
_ALLOWED_CORRECTION_FIELDS = {"correction", "confirm_incomplete"}


def _session_factory() -> sessionmaker[Session] | None:
    factory = current_app.extensions.get("db_session_factory")
    return factory if factory is not None else None


def _error_response(
    code: str,
    message: str,
    status_code: int,
) -> tuple[Response, int]:
    response = jsonify({"error": code, "message": message})
    response.headers["Cache-Control"] = "no-store"
    return response, status_code


def _no_store_json(payload: dict[str, object]) -> Response:
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


def _service_or_error() -> ClassificationService | tuple[Response, int]:
    session_factory = _session_factory()
    if session_factory is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before accessing classifications.",
            503,
        )
    return ClassificationService(session_factory)


def _preview_service_or_error() -> (
    ClassificationPreviewService | tuple[Response, int]
):
    session_factory = _session_factory()
    if session_factory is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before accessing message previews.",
            503,
        )
    try:
        validate_google_oauth_settings(current_app.config)
        token_cipher = TokenCipher(
            str(current_app.config["GOOGLE_TOKEN_ENCRYPTION_KEY"])
        )
    except RuntimeError:
        current_app.logger.error("Gmail preview configuration is invalid.")
        return _error_response(
            "gmail_configuration_invalid",
            "Gmail preview is not configured.",
            503,
        )
    return ClassificationPreviewService(
        session_factory,
        token_cipher,
        current_app.config,
    )


def _workflow_error(error: ClassificationWorkflowError) -> tuple[Response, int]:
    if error.code in {"invalid_extraction", "incomplete_correction"}:
        return _error_response(
            "invalid_correction",
            "The correction is incomplete or contains invalid values.",
            400,
        )
    if error.code == "classification_not_found":
        return _error_response(
            "classification_not_found",
            "The classification was not found.",
            404,
        )
    return _error_response(
        "classification_unavailable",
        "The classification request could not be completed.",
        503,
    )


def _preview_error(error: ClassificationPreviewError) -> tuple[Response, int]:
    if error.code == "classification_not_found":
        return _error_response(
            "classification_not_found",
            "The classification is not available for review.",
            404,
        )
    if error.code == "google_account_not_found":
        return _error_response(
            "google_account_not_found",
            "Connect Gmail to preview this message.",
            404,
        )
    if error.code == "reauthorization_required":
        return _error_response(
            "reauthorization_required",
            "Reconnect Gmail to preview this message.",
            409,
        )
    if error.code == "gmail_message_not_found":
        return _error_response(
            "gmail_message_not_found",
            "This message is no longer available in Gmail.",
            404,
        )
    if error.code == "gmail_permission_denied":
        return _error_response(
            "gmail_permission_denied",
            "Gmail did not allow access to this message.",
            403,
        )
    if error.code == "gmail_message_content_invalid":
        return _error_response(
            "gmail_message_content_unavailable",
            "The message content could not be displayed.",
            502,
        )
    return _error_response(
        "gmail_preview_unavailable",
        "The message preview could not be loaded. Try again.",
        503,
    )


@classifications_blueprint.get("/classifications/review")
def list_review_required() -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)

    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        classifications = service.list_review_required(user_id)
    except SQLAlchemyError:
        current_app.logger.error("Classification review queue lookup failed.")
        return _error_response(
            "database_unavailable",
            "The classification review queue could not be loaded.",
            503,
        )
    return _no_store_json({"classifications": classifications})


@classifications_blueprint.get(
    "/classifications/<uuid:classification_id>/preview"
)
def get_review_preview(
    classification_id: uuid.UUID,
) -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)

    service = _preview_service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        preview = service.get_preview(user_id, classification_id)
    except ClassificationPreviewError as error:
        return _preview_error(error)
    except SQLAlchemyError:
        current_app.logger.error("Classification message preview lookup failed.")
        return _error_response(
            "database_unavailable",
            "The message preview could not be loaded.",
            503,
        )
    return _no_store_json({"preview": preview})


@classifications_blueprint.put(
    "/classifications/<uuid:classification_id>/correction"
)
def save_correction(
    classification_id: uuid.UUID,
) -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)

    try:
        payload = request.get_json()
    except (BadRequest, UnsupportedMediaType):
        return _error_response("invalid_json", "Send a JSON request body.", 400)
    if (
        not isinstance(payload, Mapping)
        or "correction" not in payload
        or not set(payload) <= _ALLOWED_CORRECTION_FIELDS
        or (
            "confirm_incomplete" in payload
            and not isinstance(payload["confirm_incomplete"], bool)
        )
    ):
        return _error_response(
            "invalid_request",
            "Send only a correction object.",
            400,
        )

    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        classification = service.save_correction(
            user_id,
            classification_id,
            payload["correction"],
            confirm_incomplete=payload.get("confirm_incomplete", False),
        )
    except ClassificationWorkflowError as error:
        return _workflow_error(error)
    except SQLAlchemyError:
        current_app.logger.error("Classification correction could not be saved.")
        return _error_response(
            "database_unavailable",
            "The classification correction could not be saved.",
            503,
        )
    return _no_store_json({"classification": classification})
