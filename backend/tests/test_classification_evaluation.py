import json
from pathlib import Path
from typing import Any

from app.domain.classification import (
    assess_extraction,
    assess_extraction_in_context,
    parse_extraction_result,
)


_EVALUATION_DIRECTORY = Path(__file__).parents[1] / "evaluation"
_EVALUATION_SETS = (
    (_EVALUATION_DIRECTORY / "classification_cases.jsonl", 20),
    (_EVALUATION_DIRECTORY / "classification_cases_holdout_v1_exposed.jsonl", 30),
    (_EVALUATION_DIRECTORY / "classification_cases_holdout_v2_exposed.jsonl", 30),
)
_EXPECTED_DECISIONS = {
    "eligible_for_auto_accept",
    "review",
    "non_recruiting",
}
_PREFILTER_EXPECTATIONS = {"must_include", "may_include", "exclude"}
_REQUIRED_CATEGORIES = {
    "event_positive",
    "hard_positive",
    "incomplete",
    "ambiguous",
    "quoted_thread",
    "prompt_injection",
    "keyword_collision",
    "negation",
    "non_recruiting",
}


def _load_cases(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as evaluation_file:
        return [
            json.loads(line)
            for line in evaluation_file
            if line.strip()
        ]


def _assert_cases_match_domain_contract(cases: list[dict[str, Any]], minimum: int) -> None:
    assert len(cases) >= minimum
    assert _REQUIRED_CATEGORIES <= {case["category"] for case in cases}
    for case in cases:
        assert set(case) == {
            "id",
            "category",
            "message",
            "expected_decision",
            "expected",
            "expected_review_reasons",
            "prefilter_expectation",
        }
        assert set(case["message"]) == {"sender", "subject", "body"}
        assert all(isinstance(value, str) and value for value in case["message"].values())
        assert case["expected_decision"] in _EXPECTED_DECISIONS
        assert case["prefilter_expectation"] in _PREFILTER_EXPECTATIONS

        expected = parse_extraction_result(
            {
                **case["expected"],
                "confidence": 0.99,
            }
        )
        reasons = list(assess_extraction(expected))
        decision = case["expected_decision"]

        assert reasons == case["expected_review_reasons"]
        if decision == "eligible_for_auto_accept":
            assert expected.fields.is_recruiting_related
            assert not reasons
            assert case["prefilter_expectation"] == "must_include"
        elif decision == "review":
            assert expected.fields.is_recruiting_related
            assert reasons
            assert case["prefilter_expectation"] == "must_include"
        else:
            assert not expected.fields.is_recruiting_related
            assert not reasons
            assert case["prefilter_expectation"] != "must_include"


def test_classification_evaluation_sets_match_domain_contract() -> None:
    all_ids: list[str] = []
    for evaluation_set, minimum in _EVALUATION_SETS:
        cases = _load_cases(evaluation_set)
        _assert_cases_match_domain_contract(cases, minimum)
        all_ids.extend(case["id"] for case in cases)

    assert len(all_ids) == len(set(all_ids))


def test_exposed_conflicting_period_case_matches_contextual_review_rule() -> None:
    dataset = _EVALUATION_DIRECTORY / "classification_cases_holdout_v3_exposed.jsonl"
    case = next(
        item
        for item in _load_cases(dataset)
        if item["id"] == "v3_conflicting_periods"
    )
    extraction = parse_extraction_result(
        {
            **case["expected"],
            "confidence": 0.99,
        }
    )

    assert list(
        assess_extraction_in_context(
            extraction,
            json.dumps(case["message"], ensure_ascii=False),
        )
    ) == case["expected_review_reasons"]
