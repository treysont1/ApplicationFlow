from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo
import uuid

import pytest

from app.analytics.aggregation import (
    AnalyticsApplication,
    AnalyticsEvent,
    AnalyticsFilters,
    aggregate_applications,
)


UTC_ZONE = ZoneInfo("UTC")
COMPANY_ID = uuid.uuid4()
OTHER_COMPANY_ID = uuid.uuid4()


def _event(
    event_type: str,
    occurred_at: datetime,
    *,
    interview_round: int | None = None,
) -> AnalyticsEvent:
    return AnalyticsEvent(
        id=uuid.uuid4(),
        event_type=event_type,
        interview_round=interview_round,
        occurred_at=occurred_at,
        event_action="record",
        supersedes_event_id=None,
    )


def _retraction(supersedes_event_id: uuid.UUID) -> AnalyticsEvent:
    return AnalyticsEvent(
        id=uuid.uuid4(),
        event_type=None,
        interview_round=None,
        occurred_at=None,
        event_action="retract",
        supersedes_event_id=supersedes_event_id,
    )


def _application(
    *events: AnalyticsEvent,
    company_id: uuid.UUID = COMPANY_ID,
    incomplete: bool = False,
) -> AnalyticsApplication:
    return AnalyticsApplication(
        id=uuid.uuid4(),
        company_id=company_id,
        is_incomplete=incomplete,
        events=events,
    )


def _filters(
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    company_id: uuid.UUID | None = None,
    current_status: str | None = None,
    include_eventless_in_sankey: bool = False,
    include_eventless_in_metrics: bool = False,
) -> AnalyticsFilters:
    return AnalyticsFilters(
        timezone=UTC_ZONE,
        start_date=start_date,
        end_date=end_date,
        company_id=company_id,
        current_status=current_status,
        include_eventless_in_sankey=include_eventless_in_sankey,
        include_eventless_in_metrics=include_eventless_in_metrics,
    )


def test_metrics_use_unique_complete_applications_and_keep_incomplete_in_sankey() -> None:
    application_received = datetime(2026, 1, 1, tzinfo=UTC)
    applications = [
        _application(
            _event("application_received", application_received),
            _event("interview", datetime(2026, 1, 5, tzinfo=UTC), interview_round=1),
            _event("offer", datetime(2026, 1, 10, tzinfo=UTC)),
        ),
        _application(
            _event("application_received", application_received),
            _event("rejected", datetime(2026, 1, 8, tzinfo=UTC)),
        ),
        _application(
            _event("application_received", application_received),
            _event("interview", datetime(2026, 1, 6, tzinfo=UTC), interview_round=1),
            _event("rejected", datetime(2026, 1, 9, tzinfo=UTC)),
        ),
        _application(
            _event("application_received", application_received),
            _event("interview", datetime(2026, 1, 4, tzinfo=UTC), interview_round=1),
            incomplete=True,
        ),
    ]

    result = aggregate_applications(applications, _filters())
    metrics = result.to_dict()["metrics"]

    assert result.application_count == 4
    assert metrics == {
        "application_to_interview": {
            "numerator": 2,
            "denominator": 3,
            "rate": 2 / 3,
        },
        "interview_to_offer": {
            "numerator": 1,
            "denominator": 2,
            "rate": 0.5,
        },
        "application_to_offer": {
            "numerator": 1,
            "denominator": 3,
            "rate": 1 / 3,
        },
        "application_to_rejection": {
            "numerator": 2,
            "denominator": 3,
            "rate": 2 / 3,
        },
    }
    assert sum(path.application_count for path in result.sankey_paths) == 4
    assert sum(path.incomplete_count for path in result.sankey_paths) == 1


def test_sankey_paths_preserve_skipped_stages_and_numbered_interviews() -> None:
    application = _application(
        _event("application_received", datetime(2026, 1, 1, tzinfo=UTC)),
        _event("interview", datetime(2026, 1, 2, tzinfo=UTC), interview_round=1),
        _event("interview", datetime(2026, 1, 3, tzinfo=UTC), interview_round=2),
        _event("offer", datetime(2026, 1, 4, tzinfo=UTC)),
    )

    result = aggregate_applications([application], _filters())

    assert result.sankey_paths[0].stages == (
        "application_received",
        "interview_round_1",
        "interview_round_2",
        "offer",
    )


def test_eventless_application_is_opt_in_for_sankey_and_unfiltered_metrics() -> None:
    original = _event("application_received", datetime(2026, 1, 1, tzinfo=UTC))
    application = _application(
        original,
        _retraction(original.id),
    )

    excluded = aggregate_applications([application], _filters())
    included = aggregate_applications(
        [application],
        _filters(
            include_eventless_in_sankey=True,
            include_eventless_in_metrics=True,
        ),
    )

    assert excluded.application_count == 1
    assert excluded.eventless_application_count == 1
    assert excluded.metrics["application_to_interview"].denominator == 0
    assert excluded.sankey_paths == ()
    assert included.metrics["application_to_interview"].denominator == 1
    assert included.sankey_paths[0].stages == ("application_received",)
    assert included.sankey_paths[0].no_active_event_count == 1


def test_cohort_falls_back_to_earliest_active_event_and_uses_local_inclusive_dates() -> None:
    superseded_application_received = _event(
        "application_received",
        datetime(2020, 1, 1, tzinfo=UTC),
    )
    application = _application(
        superseded_application_received,
        _retraction(superseded_application_received.id),
        _event("under_review", datetime(2026, 3, 9, 6, 30, tzinfo=UTC)),
    )
    outside_local_date = _application(
        _event("application_received", datetime(2026, 3, 9, 7, 5, tzinfo=UTC))
    )
    eventless_original = _event(
        "application_received",
        datetime(2020, 1, 1, tzinfo=UTC),
    )
    eventless = _application(eventless_original, _retraction(eventless_original.id))

    result = aggregate_applications(
        [application, outside_local_date, eventless],
        AnalyticsFilters(
            timezone=ZoneInfo("America/Los_Angeles"),
            start_date=date(2026, 3, 8),
            end_date=date(2026, 3, 8),
            include_eventless_in_sankey=True,
            include_eventless_in_metrics=True,
        ),
    )

    assert result.application_count == 1
    assert result.sankey_paths[0].stages == ("under_review",)


def test_company_and_current_status_filters_combine() -> None:
    applications = [
        _application(
            _event("application_received", datetime(2026, 1, 1, tzinfo=UTC)),
            _event("offer", datetime(2026, 1, 2, tzinfo=UTC)),
        ),
        _application(
            _event("application_received", datetime(2026, 1, 1, tzinfo=UTC)),
            _event("rejected", datetime(2026, 1, 2, tzinfo=UTC)),
        ),
        _application(
            _event("application_received", datetime(2026, 1, 1, tzinfo=UTC)),
            _event("offer", datetime(2026, 1, 2, tzinfo=UTC)),
            company_id=OTHER_COMPANY_ID,
        ),
    ]

    result = aggregate_applications(
        applications,
        _filters(company_id=COMPANY_ID, current_status="offer"),
    )

    assert result.application_count == 1
    assert result.metrics["application_to_offer"].numerator == 1
    assert result.metrics["application_to_offer"].denominator == 1


def test_conflicting_history_is_routed_to_needs_review() -> None:
    application = _application(
        _event("under_review", datetime(2026, 1, 1, tzinfo=UTC)),
        _event("application_received", datetime(2026, 1, 2, tzinfo=UTC)),
    )

    result = aggregate_applications([application], _filters())

    assert result.sankey_paths[0].stages == ("needs_review",)


def test_conflicting_terminal_outcomes_are_not_counted_as_either_outcome() -> None:
    application = _application(
        _event("application_received", datetime(2026, 1, 1, tzinfo=UTC)),
        _event("offer", datetime(2026, 1, 2, tzinfo=UTC)),
        _event("rejected", datetime(2026, 1, 3, tzinfo=UTC)),
    )

    result = aggregate_applications([application], _filters())

    assert result.sankey_paths[0].stages == ("needs_review",)
    assert result.metrics["application_to_offer"].numerator == 0
    assert result.metrics["application_to_rejection"].numerator == 0


def test_no_applications_yields_undefined_rates_and_reversed_dates_fail() -> None:
    empty = aggregate_applications([], _filters())

    assert empty.metrics["application_to_interview"].rate is None

    with pytest.raises(ValueError, match="start_date_after_end_date"):
        aggregate_applications(
            [],
            _filters(
                start_date=date(2026, 2, 1),
                end_date=date(2026, 1, 1),
            ),
        )


def test_maximum_end_date_is_inclusive_and_still_excludes_eventless_applications() -> None:
    application_at_max_date = _application(
        _event("application_received", datetime.max.replace(tzinfo=UTC))
    )
    eventless_original = _event(
        "application_received",
        datetime(2020, 1, 1, tzinfo=UTC),
    )
    eventless_application = _application(
        eventless_original,
        _retraction(eventless_original.id),
    )

    result = aggregate_applications(
        [application_at_max_date, eventless_application],
        _filters(end_date=date.max, include_eventless_in_metrics=True),
    )

    assert result.application_count == 1
    assert result.metrics["application_to_interview"].denominator == 1
