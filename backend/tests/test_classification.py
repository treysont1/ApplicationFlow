import pytest

from app.domain.classification import (
    ClassificationInputError,
    assess_extraction,
    assess_extraction_in_context,
    parse_extraction_result,
    parse_human_correction,
)
from app.domain.application_events import (
    MAX_COMPANY_LENGTH,
    MAX_PERIOD_LENGTH,
    MAX_ROLE_LENGTH,
)


def _result(**overrides: object) -> dict[str, object]:
    result: dict[str, object] = {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
        "confidence": 0.80,
    }
    result.update(overrides)
    return result


def test_accepts_complete_recruiting_result_at_fixed_threshold() -> None:
    result = parse_extraction_result(_result())

    assert assess_extraction(result) == ()
    assert result.confidence == 0.80


def test_conflicting_periods_force_review_without_rewriting_model_extraction() -> None:
    result = parse_extraction_result(
        _result(internship_period="Fall 2030", confidence=0.95)
    )

    reasons = assess_extraction_in_context(
        result,
        "Your profile lists Summer 2030, but this invitation is for Fall 2030.",
    )

    assert reasons == ("conflicting_internship_periods",)
    assert result.fields.internship_period == "Fall 2030"


@pytest.mark.parametrize(
    "message_text",
    [
        "We received your application for Summer 2030. Summer 2030 begins soon.",
        "The profile says Fall 2030, and the email says Autumn 2030.",
        "Spring 2030 and spring 2030 are the same period.",
    ],
)
def test_repeated_or_equivalent_periods_do_not_trigger_ambiguity_review(
    message_text: str,
) -> None:
    result = parse_extraction_result(_result())

    assert assess_extraction_in_context(result, message_text) == ()


def test_conflicting_periods_do_not_change_non_recruiting_decisions() -> None:
    result = parse_extraction_result(
        _result(
            is_recruiting_related=False,
            company=None,
            role=None,
            internship_period=None,
            event_type=None,
            interview_round=None,
        )
    )

    assert assess_extraction_in_context(
        result,
        "The job digest lists Summer 2030 and Fall 2030 internships.",
    ) == ()


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"confidence": 0.79}, "confidence_below_threshold"),
        ({"company": None}, "company_missing"),
        ({"role": None}, "role_missing"),
        ({"internship_period": None}, "internship_period_missing"),
        ({"event_type": None}, "event_type_missing"),
        (
            {"event_type": "interview", "interview_round": None},
            "interview_round_missing",
        ),
        (
            {"event_type": "offer", "interview_round": 1},
            "interview_round_not_applicable",
        ),
    ],
)
def test_routes_under_specified_or_low_confidence_result_to_review(
    override: dict[str, object],
    reason: str,
) -> None:
    result = parse_extraction_result(_result(**override))

    assert reason in assess_extraction(result)


def test_non_recruiting_result_does_not_require_application_fields() -> None:
    result = parse_extraction_result(
        _result(
            is_recruiting_related=False,
            company=None,
            role=None,
            internship_period=None,
            event_type=None,
            interview_round=None,
        )
    )

    assert assess_extraction(result) == ()


def test_non_recruiting_result_with_application_fields_requires_review() -> None:
    result = parse_extraction_result(
        _result(
            is_recruiting_related=False,
            company="Example Corp",
            role=None,
            internship_period=None,
            event_type=None,
            interview_round=None,
        )
    )

    assert assess_extraction(result) == (
        "non_recruiting_has_application_fields",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"confidence": True},
        {"confidence": float("nan")},
        {"confidence": 1.1},
        {"is_recruiting_related": "yes"},
        {"event_type": "ghosted"},
        {"interview_round": 0},
        {"unexpected": "value"},
    ],
)
def test_rejects_malformed_extraction_values(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ClassificationInputError):
        parse_extraction_result(_result(**overrides))


def test_human_correction_requires_complete_valid_values() -> None:
    correction = parse_human_correction(
        {
            "is_recruiting_related": True,
            "company": " Example Corp ",
            "role": "Software Engineering Intern",
            "internship_period": "Summer 2027",
            "event_type": "interview",
            "interview_round": 2,
        }
    )

    assert correction.company == "Example Corp"
    assert correction.interview_round == 2


def test_human_correction_rejects_missing_application_identity() -> None:
    with pytest.raises(ClassificationInputError, match="incomplete_correction"):
        parse_human_correction(
            {
                "is_recruiting_related": True,
                "company": "Example Corp",
                "role": None,
                "internship_period": "Summer 2027",
                "event_type": "offer",
                "interview_round": None,
            }
        )


@pytest.mark.parametrize(
    ("field", "maximum"),
    [
        ("company", MAX_COMPANY_LENGTH),
        ("role", MAX_ROLE_LENGTH),
        ("internship_period", MAX_PERIOD_LENGTH),
    ],
)
def test_classification_text_accepts_maximum_length_and_rejects_overflow(
    field: str,
    maximum: int,
) -> None:
    assert parse_extraction_result(_result(**{field: "x" * maximum}))
    with pytest.raises(ClassificationInputError, match="invalid_extraction"):
        parse_extraction_result(_result(**{field: "x" * (maximum + 1)}))


def test_classification_text_rejects_normalized_value_that_exceeds_storage_limit() -> None:
    with pytest.raises(ClassificationInputError, match="invalid_extraction"):
        parse_extraction_result(_result(company=f"{'x' * 254}ß"))
