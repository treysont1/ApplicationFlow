from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Literal


CONFIDENCE_THRESHOLD = 0.80
EventType = Literal[
    "application_received",
    "under_review",
    "online_assessment",
    "interview",
    "rejected",
    "offer",
    "withdrawn",
]
_FIELD_NAMES = {
    "is_recruiting_related",
    "company",
    "role",
    "internship_period",
    "event_type",
    "interview_round",
}
EVENT_TYPE_VALUES: dict[str, EventType] = {
    "application_received": "application_received",
    "under_review": "under_review",
    "online_assessment": "online_assessment",
    "interview": "interview",
    "rejected": "rejected",
    "offer": "offer",
    "withdrawn": "withdrawn",
}


class ClassificationInputError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ClassificationFields:
    is_recruiting_related: bool
    company: str | None
    role: str | None
    internship_period: str | None
    event_type: EventType | None
    interview_round: int | None

    def to_dict(self) -> dict[str, object]:
        return {
            "is_recruiting_related": self.is_recruiting_related,
            "company": self.company,
            "role": self.role,
            "internship_period": self.internship_period,
            "event_type": self.event_type,
            "interview_round": self.interview_round,
        }


@dataclass(frozen=True)
class ExtractionResult:
    fields: ClassificationFields
    confidence: float

    def to_dict(self) -> dict[str, object]:
        return {
            **self.fields.to_dict(),
            "confidence": self.confidence,
        }


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ClassificationInputError("invalid_extraction")
    normalized = value.strip()
    return normalized or None


def _parse_fields(value: object) -> ClassificationFields:
    if not isinstance(value, Mapping) or set(value) != _FIELD_NAMES:
        raise ClassificationInputError("invalid_extraction")

    is_recruiting_related = value["is_recruiting_related"]
    if not isinstance(is_recruiting_related, bool):
        raise ClassificationInputError("invalid_extraction")

    raw_event_type = value["event_type"]
    if raw_event_type is None:
        event_type = None
    elif not isinstance(raw_event_type, str):
        raise ClassificationInputError("invalid_extraction")
    else:
        event_type = EVENT_TYPE_VALUES.get(raw_event_type)
        if event_type is None:
            raise ClassificationInputError("invalid_extraction")

    raw_interview_round = value["interview_round"]
    if raw_interview_round is not None and (
        type(raw_interview_round) is not int or raw_interview_round < 1
    ):
        raise ClassificationInputError("invalid_extraction")

    return ClassificationFields(
        is_recruiting_related=is_recruiting_related,
        company=_optional_text(value["company"]),
        role=_optional_text(value["role"]),
        internship_period=_optional_text(value["internship_period"]),
        event_type=event_type,
        interview_round=raw_interview_round,
    )


def parse_extraction_result(value: object) -> ExtractionResult:
    if not isinstance(value, Mapping) or set(value) != _FIELD_NAMES | {"confidence"}:
        raise ClassificationInputError("invalid_extraction")

    raw_confidence = value["confidence"]
    if (
        isinstance(raw_confidence, bool)
        or not isinstance(raw_confidence, (int, float))
        or not 0 <= raw_confidence <= 1
        or not math.isfinite(raw_confidence)
    ):
        raise ClassificationInputError("invalid_extraction")

    return ExtractionResult(
        fields=_parse_fields({key: value[key] for key in _FIELD_NAMES}),
        confidence=float(raw_confidence),
    )


def assess_fields(
    fields: ClassificationFields,
    confidence: float | None = None,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if confidence is not None and confidence < CONFIDENCE_THRESHOLD:
        reasons.append("confidence_below_threshold")

    if not fields.is_recruiting_related:
        if any(
            value is not None
            for value in (
                fields.company,
                fields.role,
                fields.internship_period,
                fields.event_type,
                fields.interview_round,
            )
        ):
            reasons.append("non_recruiting_has_application_fields")
        return tuple(reasons)

    if fields.company is None:
        reasons.append("company_missing")
    if fields.role is None:
        reasons.append("role_missing")
    if fields.internship_period is None:
        reasons.append("internship_period_missing")
    if fields.event_type is None:
        reasons.append("event_type_missing")
    if fields.event_type == "interview" and fields.interview_round is None:
        reasons.append("interview_round_missing")
    elif fields.event_type != "interview" and fields.interview_round is not None:
        reasons.append("interview_round_not_applicable")
    return tuple(reasons)


def assess_extraction(result: ExtractionResult) -> tuple[str, ...]:
    return assess_fields(result.fields, result.confidence)


def parse_human_correction(value: object) -> ClassificationFields:
    fields = _parse_fields(value)
    reasons = assess_fields(fields)
    if reasons:
        raise ClassificationInputError("incomplete_correction")
    return fields
