from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import uuid

from app.domain.application_events import EVENT_TYPES, TERMINAL_EVENT_TYPES
from app.domain.application_history import (
    RecruitingEvent,
    derive_application_history,
)

_EVENT_PRIORITY: dict[str, int] = {
    event_type: index for index, event_type in enumerate(EVENT_TYPES)
}


@dataclass(frozen=True)
class AnalyticsEvent:
    id: uuid.UUID
    event_type: str | None
    interview_round: int | None
    occurred_at: datetime | None
    event_action: str
    supersedes_event_id: uuid.UUID | None


@dataclass(frozen=True)
class AnalyticsApplication:
    id: uuid.UUID
    company_id: uuid.UUID
    is_incomplete: bool
    events: tuple[AnalyticsEvent, ...]


@dataclass(frozen=True)
class AnalyticsFilters:
    timezone: tzinfo
    start_date: date | None = None
    end_date: date | None = None
    company_id: uuid.UUID | None = None
    current_status: str | None = None
    include_eventless_in_sankey: bool = False
    include_eventless_in_metrics: bool = False


@dataclass(frozen=True)
class AnalyticsMetric:
    numerator: int
    denominator: int

    @property
    def rate(self) -> float | None:
        if self.denominator == 0:
            return None
        return self.numerator / self.denominator

    def to_dict(self) -> dict[str, int | float | None]:
        return {
            "numerator": self.numerator,
            "denominator": self.denominator,
            "rate": self.rate,
        }


@dataclass(frozen=True)
class SankeyPath:
    stages: tuple[str, ...]
    application_count: int
    incomplete_count: int
    no_active_event_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "stages": list(self.stages),
            "application_count": self.application_count,
            "incomplete_count": self.incomplete_count,
            "no_active_event_count": self.no_active_event_count,
        }


@dataclass(frozen=True)
class AnalyticsResult:
    application_count: int
    eventless_application_count: int
    metrics: dict[str, AnalyticsMetric]
    sankey_paths: tuple[SankeyPath, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "application_count": self.application_count,
            "eventless_application_count": self.eventless_application_count,
            "metrics": {
                name: metric.to_dict() for name, metric in self.metrics.items()
            },
            "sankey_paths": [path.to_dict() for path in self.sankey_paths],
        }


@dataclass(frozen=True)
class _PreparedApplication:
    application: AnalyticsApplication
    active_events: tuple[AnalyticsEvent, ...]
    cohort_at: datetime | None
    current_status: str | None
    has_conflicting_history: bool


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _required_event_type(event: AnalyticsEvent) -> str:
    if event.event_type is None:
        raise ValueError("recorded_event_missing_type")
    return event.event_type


def _required_event_time(event: AnalyticsEvent) -> datetime:
    if event.occurred_at is None:
        raise ValueError("recorded_event_missing_timestamp")
    return _utc(event.occurred_at)


def _active_recorded_events(
    application: AnalyticsApplication,
) -> tuple[AnalyticsEvent, ...]:
    superseded_ids = {
        event.supersedes_event_id
        for event in application.events
        if event.supersedes_event_id is not None
    }
    return tuple(
        event
        for event in application.events
        if event.event_action == "record"
        and event.event_type is not None
        and event.occurred_at is not None
        and event.id not in superseded_ids
    )


def _cohort_at(events: tuple[AnalyticsEvent, ...]) -> datetime | None:
    application_received = [
        event
        for event in events
        if event.event_type == "application_received"
    ]
    cohort_events = application_received or list(events)
    if not cohort_events:
        return None
    return min(_required_event_time(event) for event in cohort_events)


def _stage_order(event: AnalyticsEvent) -> tuple[int, int]:
    event_type = _required_event_type(event)
    if event_type == "interview":
        return (3, event.interview_round or 0)
    if event_type in TERMINAL_EVENT_TYPES:
        return (4, _EVENT_PRIORITY[event_type])
    return (_EVENT_PRIORITY[event_type], 0)


def _stage_id(event: AnalyticsEvent) -> str:
    event_type = _required_event_type(event)
    if event_type == "interview":
        return f"interview_round_{event.interview_round}"
    return event_type


def _prepare_application(
    application: AnalyticsApplication,
) -> _PreparedApplication:
    active_events = _active_recorded_events(application)
    history = derive_application_history(
        RecruitingEvent(
            event_type=_required_event_type(event),
            occurred_at=_required_event_time(event),
            interview_round=event.interview_round,
        )
        for event in active_events
    )
    return _PreparedApplication(
        application=application,
        active_events=active_events,
        cohort_at=_cohort_at(active_events),
        current_status=history.current_status,
        has_conflicting_history=bool(history.data_quality_issues),
    )


def _date_bounds(filters: AnalyticsFilters) -> tuple[datetime | None, datetime | None]:
    if (
        filters.start_date is not None
        and filters.end_date is not None
        and filters.start_date > filters.end_date
    ):
        raise ValueError("start_date_after_end_date")
    start_at = (
        datetime.combine(filters.start_date, time.min, tzinfo=filters.timezone)
        .astimezone(UTC)
        if filters.start_date is not None
        else None
    )
    end_at = (
        datetime.combine(
            filters.end_date + timedelta(days=1),
            time.min,
            tzinfo=filters.timezone,
        ).astimezone(UTC)
        if filters.end_date is not None and filters.end_date < date.max
        else None
    )
    return start_at, end_at


def _matches_date_range(
    cohort_at: datetime | None,
    start_at: datetime | None,
    end_at: datetime | None,
    has_date_filter: bool,
) -> bool:
    if not has_date_filter:
        return True
    if cohort_at is None:
        return False
    return (start_at is None or cohort_at >= start_at) and (
        end_at is None or cohort_at < end_at
    )


def _sankey_path(
    prepared: _PreparedApplication,
    filters: AnalyticsFilters,
) -> tuple[str, ...] | None:
    if not prepared.active_events:
        if filters.include_eventless_in_sankey:
            return ("application_received",)
        return None
    if prepared.has_conflicting_history:
        return ("needs_review",)

    ordered_events = sorted(
        prepared.active_events,
        key=lambda event: (
            _required_event_time(event),
            _stage_order(event),
        ),
    )
    stages: list[str] = []
    for event in ordered_events:
        stage = _stage_id(event)
        if not stages or stage != stages[-1]:
            stages.append(stage)
    return tuple(stages)


def aggregate_applications(
    applications: Iterable[AnalyticsApplication],
    filters: AnalyticsFilters,
) -> AnalyticsResult:
    start_at, end_at = _date_bounds(filters)
    has_date_filter = filters.start_date is not None or filters.end_date is not None
    prepared_applications = [
        _prepare_application(application)
        for application in applications
    ]
    selected = [
        prepared
        for prepared in prepared_applications
        if (
            filters.company_id is None
            or prepared.application.company_id == filters.company_id
        )
        and (
            filters.current_status is None
            or prepared.current_status == filters.current_status
        )
        and _matches_date_range(
            prepared.cohort_at,
            start_at,
            end_at,
            has_date_filter,
        )
    ]

    complete_for_metrics = [
        prepared
        for prepared in selected
        if not prepared.application.is_incomplete
        and (
            bool(prepared.active_events)
            or filters.include_eventless_in_metrics
        )
    ]
    with_interview = [
        prepared
        for prepared in complete_for_metrics
        if any(event.event_type == "interview" for event in prepared.active_events)
    ]

    metrics = {
        "application_to_interview": AnalyticsMetric(
            numerator=len(with_interview),
            denominator=len(complete_for_metrics),
        ),
        "interview_to_offer": AnalyticsMetric(
            numerator=sum(
                prepared.current_status == "offer" for prepared in with_interview
            ),
            denominator=len(with_interview),
        ),
        "application_to_offer": AnalyticsMetric(
            numerator=sum(
                prepared.current_status == "offer"
                for prepared in complete_for_metrics
            ),
            denominator=len(complete_for_metrics),
        ),
        "application_to_rejection": AnalyticsMetric(
            numerator=sum(
                prepared.current_status == "rejected"
                for prepared in complete_for_metrics
            ),
            denominator=len(complete_for_metrics),
        ),
    }

    path_counts: dict[tuple[str, ...], list[int]] = defaultdict(lambda: [0, 0, 0])
    eventless_count = sum(not prepared.active_events for prepared in selected)
    for prepared in selected:
        path = _sankey_path(prepared, filters)
        if path is None:
            continue
        counts = path_counts[path]
        counts[0] += 1
        counts[1] += int(prepared.application.is_incomplete)
        counts[2] += int(not prepared.active_events)

    sankey_paths = tuple(
        SankeyPath(
            stages=stages,
            application_count=counts[0],
            incomplete_count=counts[1],
            no_active_event_count=counts[2],
        )
        for stages, counts in sorted(path_counts.items())
    )

    return AnalyticsResult(
        application_count=len(selected),
        eventless_application_count=eventless_count,
        metrics=metrics,
        sankey_paths=sankey_paths,
    )
