from datetime import UTC, datetime

from app.domain.application_history import (
    RecruitingEvent,
    derive_application_history,
    normalize_identity_value,
)


def test_status_uses_most_advanced_event_and_flags_out_of_order_timestamps() -> None:
    history = derive_application_history(
        [
            RecruitingEvent(
                "application_received",
                datetime(2026, 12, 2, tzinfo=UTC),
            ),
            RecruitingEvent("interview", datetime(2026, 12, 1, tzinfo=UTC), 1),
        ]
    )

    assert history.current_status == "interview"
    assert history.data_quality_issues == ("event_order_conflict",)


def test_conflicting_terminal_outcomes_withhold_current_status() -> None:
    history = derive_application_history(
        [
            RecruitingEvent("offer", datetime(2026, 12, 1, tzinfo=UTC)),
            RecruitingEvent("rejected", datetime(2026, 12, 2, tzinfo=UTC)),
        ]
    )

    assert history.current_status is None
    assert history.data_quality_issues == ("conflicting_terminal_outcomes",)


def test_terminal_status_is_preserved_when_later_progression_is_invalid() -> None:
    history = derive_application_history(
        [
            RecruitingEvent("rejected", datetime(2026, 12, 1, tzinfo=UTC)),
            RecruitingEvent(
                "under_review",
                datetime(2026, 12, 2, tzinfo=UTC),
            ),
        ]
    )

    assert history.current_status == "rejected"
    assert history.data_quality_issues == ("event_after_terminal",)


def test_interviews_are_ordered_by_round() -> None:
    history = derive_application_history(
        [
            RecruitingEvent("interview", datetime(2026, 12, 1, tzinfo=UTC), 2),
            RecruitingEvent("interview", datetime(2026, 12, 2, tzinfo=UTC), 1),
        ]
    )

    assert history.current_status == "interview"
    assert history.data_quality_issues == ("event_order_conflict",)


def test_identity_normalization_collapses_case_and_whitespace() -> None:
    assert normalize_identity_value("  Software   Engineering INTERN ") == (
        "software engineering intern"
    )
