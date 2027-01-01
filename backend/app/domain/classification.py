from collections.abc import Mapping
from dataclasses import dataclass
import math
import re

from app.domain.application_events import (
    EVENT_TYPE_VALUES,
    EventType,
    MAX_COMPANY_LENGTH,
    MAX_PERIOD_LENGTH,
    MAX_ROLE_LENGTH,
)


CONFIDENCE_THRESHOLD = 0.80
_FIELD_NAMES = {
    "is_recruiting_related",
    "company",
    "role",
    "internship_period",
    "event_type",
    "interview_round",
}
_INTERNSHIP_PERIOD_REFERENCE = re.compile(
    r"\b(?P<season>spring|summer|fall|autumn|winter)[\s,]+(?P<year>20\d{2})\b",
    re.IGNORECASE,
)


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


def _optional_text(value: object, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ClassificationInputError("invalid_extraction")
    normalized = value.strip()
    if (
        len(normalized) > max_length
        or len(" ".join(normalized.split()).casefold()) > max_length
    ):
        raise ClassificationInputError("invalid_extraction")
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
        company=_optional_text(value["company"], MAX_COMPANY_LENGTH),
        role=_optional_text(value["role"], MAX_ROLE_LENGTH),
        internship_period=_optional_text(
            value["internship_period"],
            MAX_PERIOD_LENGTH,
        ),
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


def assess_extraction_in_context(
    result: ExtractionResult,
    message_text: str,
) -> tuple[str, ...]:
    return assess_fields_in_context(
        result.fields,
        message_text,
        result.confidence,
    )


def assess_fields_in_context(
    fields: ClassificationFields,
    message_text: str,
    confidence: float | None = None,
) -> tuple[str, ...]:
    reasons = list(assess_fields(fields, confidence))
    if not fields.is_recruiting_related:
        return tuple(reasons)

    periods = {
        (
            "fall" if match.group("season").casefold() == "autumn"
            else match.group("season").casefold(),
            match.group("year"),
        )
        for match in _INTERNSHIP_PERIOD_REFERENCE.finditer(message_text)
    }
    if len(periods) > 1:
        if "internship_period_missing" in reasons:
            reasons.remove("internship_period_missing")
        reasons.append("conflicting_internship_periods")
    return tuple(reasons)


def parse_human_correction(
    value: object,
    *,
    allow_incomplete: bool = False,
) -> ClassificationFields:
    fields = _parse_fields(value)
    reasons = assess_fields(fields)
    if allow_incomplete and fields.is_recruiting_related:
        allowed_missing_fields = {"role_missing", "internship_period_missing"}
        if (
            fields.company is not None
            and fields.event_type is not None
            and not set(reasons) - allowed_missing_fields
        ):
            return fields
    if reasons:
        raise ClassificationInputError("incomplete_correction")
    return fields
