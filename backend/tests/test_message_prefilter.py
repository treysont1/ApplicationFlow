import json
from pathlib import Path
from typing import Any

import pytest

from app.domain.message_prefilter import message_may_be_recruiting


_EVALUATION_DIRECTORY = Path(__file__).parents[1] / "evaluation"
_EVALUATION_SETS = (
    "classification_cases.jsonl",
    "classification_cases_holdout_v1_exposed.jsonl",
    "classification_cases_holdout_v2_exposed.jsonl",
)


def _load_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for filename in _EVALUATION_SETS:
        with (_EVALUATION_DIRECTORY / filename).open(encoding="utf-8") as source:
            cases.extend(
                json.loads(line)
                for line in source
                if line.strip()
            )
    return cases


def _message_text(case: dict[str, Any]) -> str:
    return "\n".join(case["message"].values())


def test_prefilter_includes_every_synthetic_recruiting_case() -> None:
    missed = [
        case["id"]
        for case in _load_cases()
        if case["prefilter_expectation"] == "must_include"
        and not message_may_be_recruiting(_message_text(case))
    ]

    assert missed == []


@pytest.mark.parametrize("message_text", ["", "Delivery delayed", "Class moved"])
def test_prefilter_rejects_text_without_recruiting_signals(
    message_text: str,
) -> None:
    assert not message_may_be_recruiting(message_text)


def test_prefilter_rejects_non_string_input() -> None:
    with pytest.raises(TypeError, match="message_text must be a string"):
        message_may_be_recruiting(None)  # type: ignore[arg-type]
