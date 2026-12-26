from datetime import date
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.api.session_auth import current_user_id
from app.analytics.aggregation import AnalyticsFilters
from app.domain.application_events import EVENT_TYPES
from app.services.analytics import AnalyticsService


analytics_blueprint = Blueprint("analytics", __name__)

_ALLOWED_FILTERS = frozenset(
    {
        "start_date",
        "end_date",
        "timezone",
        "company_id",
        "current_status",
        "include_eventless_in_sankey",
        "include_eventless_in_metrics",
    }
)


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


def _session_factory() -> sessionmaker[Session] | None:
    factory = current_app.extensions.get("db_session_factory")
    return factory if factory is not None else None


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _parse_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _parse_boolean(value: str | None) -> bool | None:
    if value is None:
        return False
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def _parse_filters() -> AnalyticsFilters | tuple[Response, int]:
    if set(request.args) - _ALLOWED_FILTERS:
        return _error_response(
            "invalid_analytics_filter",
            "Use only supported analytics filters.",
            400,
        )
    if any(len(request.args.getlist(name)) != 1 for name in request.args):
        return _error_response(
            "invalid_analytics_filter",
            "Provide each analytics filter at most once.",
            400,
        )

    start_date_value = request.args.get("start_date")
    end_date_value = request.args.get("end_date")
    start_date = _parse_date(start_date_value)
    end_date = _parse_date(end_date_value)
    if (
        (start_date_value is not None and start_date is None)
        or (end_date_value is not None and end_date is None)
    ):
        return _error_response(
            "invalid_analytics_filter",
            "Dates must use the YYYY-MM-DD format.",
            400,
        )
    if (
        start_date is not None
        and end_date is not None
        and start_date > end_date
    ):
        return _error_response(
            "invalid_analytics_filter",
            "The start date must not be after the end date.",
            400,
        )

    timezone_name = request.args.get("timezone")
    if (start_date is not None or end_date is not None) and timezone_name is None:
        return _error_response(
            "invalid_analytics_filter",
            "Provide an IANA timezone when filtering by date.",
            400,
        )
    if timezone_name is None:
        timezone_name = "UTC"
    try:
        timezone = ZoneInfo(timezone_name)
    except (ValueError, ZoneInfoNotFoundError):
        return _error_response(
            "invalid_analytics_filter",
            "Provide a valid IANA timezone.",
            400,
        )

    company_value = request.args.get("company_id")
    company_id = _parse_uuid(company_value) if company_value is not None else None
    if company_value is not None and company_id is None:
        return _error_response(
            "invalid_analytics_filter",
            "Provide a valid company ID.",
            400,
        )

    current_status = request.args.get("current_status")
    if current_status is not None and current_status not in EVENT_TYPES:
        return _error_response(
            "invalid_analytics_filter",
            "Provide a supported current status.",
            400,
        )

    include_eventless_in_sankey = _parse_boolean(
        request.args.get("include_eventless_in_sankey")
    )
    include_eventless_in_metrics = _parse_boolean(
        request.args.get("include_eventless_in_metrics")
    )
    if (
        include_eventless_in_sankey is None
        or include_eventless_in_metrics is None
    ):
        return _error_response(
            "invalid_analytics_filter",
            "Eventless inclusion filters must be true or false.",
            400,
        )

    return AnalyticsFilters(
        timezone=timezone,
        start_date=start_date,
        end_date=end_date,
        company_id=company_id,
        current_status=current_status,
        include_eventless_in_sankey=include_eventless_in_sankey,
        include_eventless_in_metrics=include_eventless_in_metrics,
    )


@analytics_blueprint.get("/analytics")
def get_analytics() -> tuple[Response, int] | Response:
    user_id = current_user_id()
    if user_id is None:
        return _error_response("authentication_required", "Sign in first.", 401)

    filters = _parse_filters()
    if isinstance(filters, tuple):
        return filters

    session_factory = _session_factory()
    if session_factory is None:
        return _error_response(
            "database_not_configured",
            "Configure the database before accessing analytics.",
            503,
        )

    try:
        analytics = AnalyticsService(session_factory).get_analytics(user_id, filters)
    except OverflowError:
        return _error_response(
            "invalid_analytics_filter",
            "The date range is outside the supported range.",
            400,
        )
    except SQLAlchemyError:
        current_app.logger.error("Analytics could not be loaded.")
        return _error_response(
            "database_unavailable",
            "Analytics could not be loaded.",
            503,
        )
    return _no_store_json({"analytics": analytics})
