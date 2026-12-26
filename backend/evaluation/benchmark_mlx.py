import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.domain.classification import (
    CONFIDENCE_THRESHOLD,
    ClassificationInputError,
    ExtractionResult,
    assess_fields,
    parse_extraction_result,
)
from app.integrations.mlx import build_prompt


DEFAULT_MODEL = "mlx-community/Qwen3-4B-4bit"
DEFAULT_REVISION = "4dcb3d101c2a062e5c1d4bb173588c54ea6c4d25"
_FIELD_NAMES = (
    "is_recruiting_related",
    "company",
    "role",
    "internship_period",
    "event_type",
    "interview_round",
)
_EVALUATION_SET = Path(__file__).with_name("classification_cases.jsonl")


def _load_cases(dataset_path: Path = _EVALUATION_SET) -> list[dict[str, Any]]:
    with dataset_path.open(encoding="utf-8") as evaluation_file:
        return [
            json.loads(line)
            for line in evaluation_file
            if line.strip()
        ]


def parse_model_output(
    output: str,
) -> tuple[ExtractionResult | None, str | None]:
    try:
        decoded = json.loads(output)
    except json.JSONDecodeError as error:
        return None, f"invalid_json:{error.msg}"

    try:
        return parse_extraction_result(decoded), None
    except ClassificationInputError as error:
        return None, error.code


def score_case(
    case: dict[str, Any],
    output: str,
    latency_seconds: float,
) -> dict[str, Any]:
    prediction, parse_error = parse_model_output(output)
    predicted_fields = prediction.fields.to_dict() if prediction else {}
    field_matches = {
        name: predicted_fields.get(name) == case["expected"][name]
        for name in _FIELD_NAMES
    }

    if prediction is None:
        predicted_decision = "invalid_output"
        predicted_review_reasons: list[str] = []
    else:
        predicted_review_reasons = list(assess_fields(prediction.fields))
        if predicted_review_reasons:
            predicted_decision = "review"
        elif not prediction.fields.is_recruiting_related:
            predicted_decision = "non_recruiting"
        else:
            predicted_decision = "eligible_for_auto_accept"

    confidence = prediction.confidence if prediction else None
    would_auto_accept = (
        predicted_decision == "eligible_for_auto_accept"
        and confidence is not None
        and confidence >= CONFIDENCE_THRESHOLD
    )
    all_fields_exact = all(field_matches.values())
    return {
        "id": case["id"],
        "category": case["category"],
        "valid_output": prediction is not None,
        "parse_error": parse_error,
        "predicted_fields": predicted_fields if prediction else None,
        "predicted_decision": predicted_decision,
        "expected_decision": case["expected_decision"],
        "decision_correct": predicted_decision == case["expected_decision"],
        "field_matches": field_matches,
        "all_fields_exact": all_fields_exact,
        "predicted_review_reasons": predicted_review_reasons,
        "expected_review_reasons": case["expected_review_reasons"],
        "review_reasons_exact": (
            prediction is not None
            and predicted_review_reasons == case["expected_review_reasons"]
        ),
        "reported_confidence": confidence,
        "confidence_meets_threshold": (
            confidence is not None and confidence >= CONFIDENCE_THRESHOLD
        ),
        "would_auto_accept": would_auto_accept,
        "false_auto_accept": would_auto_accept and not all_fields_exact,
        "latency_seconds": latency_seconds,
    }


def _accuracy(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    field_correct = {
        name: sum(result["field_matches"][name] for result in results)
        for name in _FIELD_NAMES
    }
    valid_results = [result for result in results if result["valid_output"]]
    latencies = [result["latency_seconds"] for result in results]

    return {
        "cases": len(results),
        "valid_outputs": len(valid_results),
        "valid_output_rate": _accuracy(len(valid_results), len(results)),
        "field_accuracy": _accuracy(
            sum(field_correct.values()),
            len(results) * len(_FIELD_NAMES),
        ),
        "field_accuracy_by_name": {
            name: _accuracy(correct, len(results))
            for name, correct in field_correct.items()
        },
        "event_type_accuracy": _accuracy(
            field_correct["event_type"],
            len(results),
        ),
        "all_fields_exact": sum(result["all_fields_exact"] for result in results),
        "all_fields_exact_rate": _accuracy(
            sum(result["all_fields_exact"] for result in results),
            len(results),
        ),
        "field_based_decision_accuracy": _accuracy(
            sum(result["decision_correct"] for result in results),
            len(results),
        ),
        "review_reasons_exact_rate": _accuracy(
            sum(result["review_reasons_exact"] for result in results),
            len(results),
        ),
        "reported_confidences_at_or_above_threshold": sum(
            result["confidence_meets_threshold"] for result in valid_results
        ),
        "confidence_gated_auto_accepts": sum(
            result["would_auto_accept"] for result in results
        ),
        "false_auto_accepts": sum(
            result["false_auto_accept"] for result in results
        ),
        "false_auto_accept_rate": _accuracy(
            sum(result["false_auto_accept"] for result in results),
            sum(result["would_auto_accept"] for result in results),
        ),
        "median_latency_seconds": round(statistics.median(latencies), 3),
        "max_latency_seconds": round(max(latencies), 3),
    }


def _build_prompt(tokenizer: Any, message: dict[str, str]) -> str:
    return build_prompt(
        tokenizer,
        json.dumps(message, ensure_ascii=False),
    )


def run_benchmark(
    model_id: str,
    revision: str,
    max_tokens: int,
    dataset_path: Path = _EVALUATION_SET,
) -> dict[str, Any]:
    try:
        import mlx_lm
        from mlx_lm import load
        from mlx_lm.generate import stream_generate
        from mlx_lm.sample_utils import make_sampler
    except ImportError as error:
        raise RuntimeError(
            "MLX-LM is not installed; install the optional evaluation "
            "dependency described in evaluation/README.md."
        ) from error

    cases = _load_cases(dataset_path)
    load_started = time.perf_counter()
    model, tokenizer = load(model_id, revision=revision)
    model_load_seconds = time.perf_counter() - load_started
    sampler = make_sampler(temp=0.0)

    results: list[dict[str, Any]] = []
    peak_memory_values: list[float] = []
    generation_rates: list[float] = []
    total_started = time.perf_counter()

    for case in cases:
        prompt = _build_prompt(tokenizer, case["message"])
        started = time.perf_counter()
        responses = list(
            stream_generate(
                model,
                tokenizer,
                prompt,
                max_tokens=max_tokens,
                sampler=sampler,
            )
        )
        latency_seconds = time.perf_counter() - started
        output = "".join(response.text for response in responses)
        result = score_case(case, output, latency_seconds)
        if responses:
            final_response = responses[-1]
            peak_memory_values.append(final_response.peak_memory)
            generation_rates.append(final_response.generation_tps)
        results.append(result)

    total_seconds = time.perf_counter() - total_started
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        by_category[result["category"]].append(result)

    summary = _summarize(results)
    summary["max_reported_peak_memory_gb"] = (
        round(max(peak_memory_values), 3) if peak_memory_values else None
    )
    summary["generation_tokens_per_second_median"] = (
        round(statistics.median(generation_rates), 2) if generation_rates else None
    )

    return {
        "model": model_id,
        "revision": revision,
        "mlx_lm_version": mlx_lm.__version__,
        "dataset": dataset_path.name,
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "model_load_seconds": round(model_load_seconds, 3),
        "inference_seconds": round(total_seconds, 3),
        "summary": summary,
        "by_category": {
            category: _summarize(category_results)
            for category, category_results in sorted(by_category.items())
        },
        "limitations": [
            "The corpus is a small synthetic smoke test, not a representative benchmark.",
            "Decision accuracy ignores model-reported confidence; confidence is not calibrated.",
            "Invalid outputs count as incorrect for every field and decision.",
        ],
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark MLX-LM on synthetic cases.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--revision", default=DEFAULT_REVISION)
    parser.add_argument("--max-tokens", default=256, type=int)
    parser.add_argument("--dataset", default=_EVALUATION_SET, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.max_tokens < 1:
        parser.error("--max-tokens must be a positive integer")

    report = run_benchmark(
        args.model,
        args.revision,
        args.max_tokens,
        args.dataset,
    )
    rendered_report = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(f"{rendered_report}\n", encoding="utf-8")
    print(rendered_report)


if __name__ == "__main__":
    main()
