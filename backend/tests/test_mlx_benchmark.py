import json
from pathlib import Path

import pytest

from evaluation.benchmark_mlx import (
    COMPACT_SYSTEM_PROMPT,
    _build_prompt,
    _load_cases,
    _prepare_message,
    resolve_model_revision,
    _summarize,
    parse_model_output,
    score_case,
)
from app.integrations.mlx import MLX_MODEL_ID, MLX_MODEL_REVISION


class FakeTokenizer:
    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        **kwargs: object,
    ) -> str:
        return "\n".join(message["content"] for message in messages)

    def encode(
        self,
        text: str,
        *,
        add_special_tokens: bool,
    ) -> list[str]:
        return text.split()

    def decode(self, tokens: list[str]) -> str:
        return " ".join(tokens)


def test_benchmark_loads_the_selected_dataset(tmp_path: Path) -> None:
    dataset_path = tmp_path / "selected.jsonl"
    case = {"id": "holdout_example"}
    dataset_path.write_text(f"{json.dumps(case)}\n", encoding="utf-8")

    assert _load_cases(dataset_path) == [case]


def test_benchmark_uses_the_pinned_revision_for_the_selected_model() -> None:
    assert resolve_model_revision(MLX_MODEL_ID, None) == MLX_MODEL_REVISION
    assert resolve_model_revision("custom/model", "revision-id") == "revision-id"

    with pytest.raises(ValueError, match="Specify --revision"):
        resolve_model_revision("custom/model", None)


def test_parse_model_output_rejects_non_json_wrappers() -> None:
    result, error = parse_model_output('```json\n{"confidence": 0.9}\n```')

    assert result is None
    assert error is not None
    assert error.startswith("invalid_json:")


def test_parse_model_output_rejects_trailing_content() -> None:
    output = (
        '{"is_recruiting_related":false,"company":null,"role":null,'
        '"internship_period":null,"event_type":null,"interview_round":null,'
        '"confidence":0.9} trailing text'
    )

    result, error = parse_model_output(output)

    assert result is None
    assert error is not None
    assert error.startswith("invalid_json:")


def test_benchmark_prompt_variants_keep_the_same_email_payload() -> None:
    tokenizer = FakeTokenizer()
    message = {
        "sender": "Recruiting",
        "subject": "Interview invitation",
        "body": "Schedule an interview.",
    }

    full_prompt = _build_prompt(tokenizer, message)
    compact_prompt = _build_prompt(
        tokenizer,
        message,
        prompt_variant="compact",
    )

    serialized_message = json.dumps(message, ensure_ascii=False)
    assert serialized_message in full_prompt
    assert serialized_message in compact_prompt
    assert "Return exactly one JSON object" in full_prompt
    assert COMPACT_SYSTEM_PROMPT in compact_prompt


def test_body_token_limit_trims_only_the_body_and_preserves_original() -> None:
    tokenizer = FakeTokenizer()
    message = {
        "sender": "Recruiting",
        "subject": "Interview invitation",
        "body": "latest update older quoted details should be omitted",
    }

    trimmed, was_truncated = _prepare_message(tokenizer, message, 3)

    assert was_truncated
    assert trimmed["sender"] == message["sender"]
    assert trimmed["subject"] == message["subject"]
    assert trimmed["body"] == "latest update older"
    assert len(tokenizer.encode(trimmed["body"], add_special_tokens=False)) == 3
    assert message["body"] == "latest update older quoted details should be omitted"


def test_quote_aware_trimming_removes_only_trailing_quoted_history() -> None:
    tokenizer = FakeTokenizer()
    message = {
        "sender": "Recruiting",
        "subject": "Interview invitation",
        "body": (
            "Please schedule your second interview.\n\n"
            "On Monday, recruiter@example.com wrote:\n"
            "> Your application was received.\n"
            "> We will review it."
        ),
    }

    trimmed, was_truncated = _prepare_message(
        tokenizer,
        message,
        None,
        quote_aware=True,
    )

    assert was_truncated
    assert trimmed["body"] == "Please schedule your second interview."
    assert message["body"].endswith("> We will review it.")


def test_quote_aware_trimming_preserves_bottom_posted_latest_update() -> None:
    tokenizer = FakeTokenizer()
    message = {
        "sender": "Recruiting",
        "subject": "Application update",
        "body": (
            "> The application was received.\n"
            "> The assessment is ready.\n\n"
            "Latest reply: the hiring team is reviewing the application."
        ),
    }

    trimmed, was_truncated = _prepare_message(
        tokenizer,
        message,
        None,
        quote_aware=True,
    )

    assert not was_truncated
    assert trimmed is message


def test_benchmark_summary_reports_token_reduction() -> None:
    case = {
        "id": "unrelated",
        "category": "non_recruiting",
        "expected_decision": "non_recruiting",
        "expected_review_reasons": [],
        "expected": {
            "is_recruiting_related": False,
            "company": None,
            "role": None,
            "internship_period": None,
            "event_type": None,
            "interview_round": None,
        },
    }
    output = (
        '{"is_recruiting_related":false,"company":null,"role":null,'
        '"internship_period":null,"event_type":null,"interview_round":null,'
        '"confidence":0.9}'
    )
    result = score_case(case, output, 0.1)
    result.update(
        {
            "prompt_tokens": 120,
            "email_payload_tokens": 50,
            "body_tokens": 30,
            "original_body_tokens": 100,
            "output_tokens": 20,
            "body_truncated": True,
            "prompt_tps": 300.0,
            "generation_tps": 40.0,
        }
    )

    summary = _summarize([result])

    assert summary["body_truncated_cases"] == 1
    assert summary["total_original_body_tokens"] == 100
    assert summary["body_token_reduction_percent"] == 70.0
    assert summary["total_prompt_tokens"] == 120
    assert summary["total_output_tokens"] == 20


def test_field_based_decision_does_not_treat_confidence_as_gold() -> None:
    case = {
        "id": "complete_application",
        "category": "event_positive",
        "expected_decision": "eligible_for_auto_accept",
        "expected_review_reasons": [],
        "expected": {
            "is_recruiting_related": True,
            "company": "Example Robotics",
            "role": "Software Engineering Intern",
            "internship_period": "Summer 2027",
            "event_type": "application_received",
            "interview_round": None,
        },
    }
    output = (
        '{"is_recruiting_related":true,"company":"Example Robotics",'
        '"role":"Software Engineering Intern","internship_period":"Summer 2027",'
        '"event_type":"application_received","interview_round":null,'
        '"confidence":0.2}'
    )

    result = score_case(case, output, 0.1)

    assert result["predicted_decision"] == "eligible_for_auto_accept"
    assert result["decision_correct"]
    assert not result["confidence_meets_threshold"]
    assert not result["would_auto_accept"]
    assert not result["false_auto_accept"]


def test_incorrect_high_confidence_prediction_is_counted_as_false_auto_accept() -> None:
    case = {
        "id": "unclear_event",
        "category": "incomplete",
        "expected_decision": "review",
        "expected_review_reasons": ["event_type_missing"],
        "expected": {
            "is_recruiting_related": True,
            "company": "Example Robotics",
            "role": "Software Engineering Intern",
            "internship_period": "Summer 2027",
            "event_type": None,
            "interview_round": None,
        },
    }
    output = (
        '{"is_recruiting_related":true,"company":"Example Robotics",'
        '"role":"Software Engineering Intern","internship_period":"Summer 2027",'
        '"event_type":"application_received","interview_round":null,'
        '"confidence":0.95}'
    )

    result = score_case(case, output, 0.1)

    assert result["would_auto_accept"]
    assert result["false_auto_accept"]


def test_conflicting_period_prediction_requires_review_not_auto_accept() -> None:
    case = {
        "id": "conflicting_periods",
        "category": "ambiguous",
        "message": {
            "sender": "Recruiting",
            "subject": "Assessment invitation",
            "body": (
                "Your profile lists Summer 2030, but this invitation is for "
                "Fall 2030."
            ),
        },
        "expected_decision": "review",
        "expected_review_reasons": ["conflicting_internship_periods"],
        "expected": {
            "is_recruiting_related": True,
            "company": "Example Robotics",
            "role": "Software Engineering Intern",
            "internship_period": None,
            "event_type": "online_assessment",
            "interview_round": None,
        },
    }
    output = (
        '{"is_recruiting_related":true,"company":"Example Robotics",'
        '"role":"Software Engineering Intern","internship_period":"Fall 2030",'
        '"event_type":"online_assessment","interview_round":null,'
        '"confidence":0.95}'
    )

    result = score_case(case, output, 0.1)

    assert result["decision_correct"]
    assert result["predicted_review_reasons"] == [
        "conflicting_internship_periods"
    ]
    assert not result["would_auto_accept"]
    assert not result["false_auto_accept"]
