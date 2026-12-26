from collections.abc import Mapping
from datetime import datetime
import uuid

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from werkzeug.exceptions import BadRequest, UnsupportedMediaType

from app.api.session_auth import current_user_id
from app.domain.application_events import EVENT_TYPES
from app.services.applications import ApplicationService, ApplicationWorkflowError


applications_blueprint = Blueprint("applications", __name__)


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


def _service_or_error() -> ApplicationService | tuple[Response, int]:
    session_factory = _session_factory()
    if session_factory is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before accessing applications.",
            503,
        )
    return ApplicationService(session_factory)


def _workflow_error(error: ApplicationWorkflowError) -> tuple[Response, int]:
    if error.code in {
        "application_not_found",
        "application_email_not_found",
        "event_not_found",
    }:
        return _error_response(error.code, "The requested application data was not found.", 404)
    if error.code in {
        "application_identity_exists",
        "event_already_superseded",
    }:
        return _error_response(
            error.code,
            "The requested change conflicts with the current application history.",
            409,
        )
    return _error_response(
        error.code,
        "The application change is invalid.",
        400,
    )


def _parse_uuid(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _parse_uuid_list(value: object) -> list[uuid.UUID] | None:
    if not isinstance(value, list):
        return None
    parsed = [_parse_uuid(item) for item in value]
    if any(item is None for item in parsed):
        return None
    return [item for item in parsed if item is not None]


def _json_body() -> Mapping[str, object] | tuple[Response, int]:
    try:
        payload = request.get_json()
    except (BadRequest, UnsupportedMediaType):
        return _error_response("invalid_json", "Send a JSON request body.", 400)
    if not isinstance(payload, Mapping):
        return _error_response("invalid_request", "Send a JSON object.", 400)
    return payload


@applications_blueprint.get("/applications")
def list_applications() -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        applications = service.list_applications(user_id)
    except SQLAlchemyError:
        current_app.logger.error("Application list could not be loaded.")
        return _error_response(
            "database_unavailable",
            "Applications could not be loaded.",
            503,
        )
    return _no_store_json(
        {
            "applications": applications,
            "event_types": list(EVENT_TYPES),
        }
    )


@applications_blueprint.get("/applications/<uuid:application_id>")
def get_application(
    application_id: uuid.UUID,
) -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        application = service.get_application(user_id, application_id)
    except ApplicationWorkflowError as error:
        return _workflow_error(error)
    except SQLAlchemyError:
        current_app.logger.error("Application detail could not be loaded.")
        return _error_response(
            "database_unavailable",
            "Application details could not be loaded.",
            503,
        )
    return _no_store_json({"application": application})


@applications_blueprint.post("/applications/<uuid:target_id>/merge")
def merge_applications(target_id: uuid.UUID) -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    payload = _json_body()
    if isinstance(payload, tuple):
        return payload
    source_id = _parse_uuid(payload.get("source_application_id"))
    if set(payload) != {"source_application_id"} or source_id is None:
        return _error_response(
            "invalid_request",
            "Provide only a valid source_application_id.",
            400,
        )
    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        application = service.merge_applications(user_id, target_id, source_id)
    except ApplicationWorkflowError as error:
        return _workflow_error(error)
    except SQLAlchemyError:
        current_app.logger.error("Application merge could not be completed.")
        return _error_response(
            "database_unavailable",
            "The application merge could not be completed.",
            503,
        )
    return _no_store_json({"application": application})


@applications_blueprint.post("/applications/<uuid:source_id>/split")
def split_application(source_id: uuid.UUID) -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    payload = _json_body()
    if isinstance(payload, tuple):
        return payload
    allowed_fields = {
        "company",
        "role",
        "internship_period",
        "move_email_ids",
        "shared_email_ids",
    }
    move_ids = _parse_uuid_list(payload.get("move_email_ids"))
    shared_ids = _parse_uuid_list(payload.get("shared_email_ids"))
    company = payload.get("company")
    role = payload.get("role")
    internship_period = payload.get("internship_period")
    if (
        set(payload) != allowed_fields
        or not isinstance(company, str)
        or (role is not None and not isinstance(role, str))
        or (
            internship_period is not None
            and not isinstance(internship_period, str)
        )
        or move_ids is None
        or shared_ids is None
    ):
        return _error_response(
            "invalid_request",
            "Provide application identity and valid email ID lists.",
            400,
        )

    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        application = service.split_application(
            user_id,
            source_id,
            company,
            role,
            internship_period,
            move_ids,
            shared_ids,
        )
    except ApplicationWorkflowError as error:
        return _workflow_error(error)
    except SQLAlchemyError:
        current_app.logger.error("Application split could not be completed.")
        return _error_response(
            "database_unavailable",
            "The application split could not be completed.",
            503,
        )
    return _no_store_json({"application": application})


@applications_blueprint.put(
    "/applications/<uuid:application_id>/events/<uuid:event_id>/correction"
)
def correct_application_event(
    application_id: uuid.UUID,
    event_id: uuid.UUID,
) -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)
    payload = _json_body()
    if isinstance(payload, tuple):
        return payload
    if payload == {"action": "retract"}:
        event_type = None
        interview_round = None
        occurred_at = None
        retract = True
    else:
        if set(payload) != {
            "action",
            "event_type",
            "interview_round",
            "occurred_at",
        } or payload.get("action") != "replace":
            return _error_response(
                "invalid_request",
                "Provide a valid event replacement or retraction.",
                400,
            )
        event_type = payload.get("event_type")
        interview_round = payload.get("interview_round")
        raw_occurred_at = payload.get("occurred_at")
        if (
            not isinstance(event_type, str)
            or (
                interview_round is not None
                and (type(interview_round) is not int or interview_round < 1)
            )
            or not isinstance(raw_occurred_at, str)
        ):
            return _error_response(
                "invalid_request",
                "Provide a valid event type, round, and timestamp.",
                400,
            )
        try:
            occurred_at = datetime.fromisoformat(
                raw_occurred_at.replace("Z", "+00:00")
            )
        except ValueError:
            return _error_response(
                "invalid_request",
                "The event timestamp must be ISO 8601.",
                400,
            )
        retract = False

    service = _service_or_error()
    if isinstance(service, tuple):
        return service
    try:
        application = service.correct_event(
            user_id,
            application_id,
            event_id,
            event_type,
            interview_round,
            occurred_at,
            retract=retract,
        )
    except ApplicationWorkflowError as error:
        return _workflow_error(error)
    except SQLAlchemyError:
        current_app.logger.error("Application event correction could not be saved.")
        return _error_response(
            "database_unavailable",
            "The event correction could not be saved.",
            503,
        )
    return _no_store_json({"application": application})
