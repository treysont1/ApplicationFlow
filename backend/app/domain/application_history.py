from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.domain.application_events import TERMINAL_EVENT_TYPES


NONTERMINAL_EVENT_ORDER = {
    "application_received": (0, 0),
    "under_review": (1, 0),
    "online_assessment": (2, 0),
}


@dataclass(frozen=True)
class RecruitingEvent:
    event_type: str
    occurred_at: datetime
    interview_round: int | None = None


@dataclass(frozen=True)
class ApplicationHistory:
    current_status: str | None
    data_quality_issues: tuple[str, ...]


def normalize_identity_value(value: str) -> str:
    return " ".join(value.split()).casefold()


def _event_order(event: RecruitingEvent) -> tuple[int, int]:
    if event.event_type == "interview":
        return (3, event.interview_round or 0)
    return NONTERMINAL_EVENT_ORDER[event.event_type]


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def derive_application_history(
    events: Iterable[RecruitingEvent],
) -> ApplicationHistory:
    event_list = list(events)
    if not event_list:
        return ApplicationHistory(None, ())

    issues: set[str] = set()
    terminals = {event.event_type for event in event_list} & TERMINAL_EVENT_TYPES
    if len(terminals) > 1:
        issues.add("conflicting_terminal_outcomes")

    nonterminal_events = [
        event
        for event in event_list
        if event.event_type not in TERMINAL_EVENT_TYPES
    ]
    chronological = sorted(
        nonterminal_events,
        key=lambda event: (_utc(event.occurred_at), _event_order(event)),
    )
    previous_order: tuple[int, int] | None = None
    for event in chronological:
        current_order = _event_order(event)
        if previous_order is not None and current_order < previous_order:
            issues.add("event_order_conflict")
        previous_order = current_order

    terminal_events = [
        event for event in event_list if event.event_type in TERMINAL_EVENT_TYPES
    ]
    if terminal_events and any(
        _utc(event.occurred_at) > min(_utc(item.occurred_at) for item in terminal_events)
        for event in nonterminal_events
    ):
        issues.add("event_after_terminal")

    if len(terminals) > 1:
        current_status = None
    elif terminals:
        current_status = next(iter(terminals))
    else:
        current_status = max(event_list, key=_event_order).event_type

    return ApplicationHistory(
        current_status=current_status,
        data_quality_issues=tuple(sorted(issues)),
    )
