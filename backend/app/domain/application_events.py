from typing import Literal


EventType = Literal[
    "application_received",
    "under_review",
    "online_assessment",
    "interview",
    "rejected",
    "offer",
    "withdrawn",
]

EVENT_TYPES: tuple[EventType, ...] = (
    "application_received",
    "under_review",
    "online_assessment",
    "interview",
    "rejected",
    "offer",
    "withdrawn",
)
EVENT_TYPE_VALUES: dict[str, EventType] = {
    event_type: event_type for event_type in EVENT_TYPES
}
TERMINAL_EVENT_TYPES = frozenset({"rejected", "offer", "withdrawn"})
MAX_COMPANY_LENGTH = 255
MAX_ROLE_LENGTH = 255
MAX_PERIOD_LENGTH = 120
