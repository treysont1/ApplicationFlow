from evaluation.benchmark_mlx import parse_model_output, score_case


def test_parse_model_output_rejects_non_json_wrappers() -> None:
    result, error = parse_model_output('```json\n{"confidence": 0.9}\n```')

    assert result is None
    assert error is not None
    assert error.startswith("invalid_json:")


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
