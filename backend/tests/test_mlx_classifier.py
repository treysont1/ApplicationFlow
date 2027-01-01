import json
import sys
from collections.abc import Iterator
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.integrations.llm import LLMAdapterError
from app.integrations.mlx import (
    COMPACT_SYSTEM_PROMPT,
    MLX_MODEL_ID,
    MLX_MODEL_REVISION,
    MLXStructuredClassifier,
    collect_json_object_responses,
)


class FakeTokenizer:
    bos_token = None

    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, str]], dict[str, object]]] = []

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        **kwargs: object,
    ) -> str:
        self.calls.append((messages, kwargs))
        return "\n".join(message["content"] for message in messages)

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return [ord(character) for character in text]

    def decode(self, tokens: list[int]) -> str:
        return "".join(chr(token) for token in tokens)


class FakeModel:
    def __init__(self) -> None:
        self.cache_build_count = 0

    def __call__(self, tokens: object, *, cache: list[object]) -> None:
        self.cache_build_count += 1


class FakeCache:
    state: object = None


def _install_fake_mlx(
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> tuple[FakeTokenizer, list[tuple[str, str]], list[dict[str, object]]]:
    tokenizer = FakeTokenizer()
    loads: list[tuple[str, str]] = []
    generations: list[dict[str, object]] = []
    mlx_lm = ModuleType("mlx_lm")
    mlx_lm.__path__ = []
    mlx_models = ModuleType("mlx_lm.models")
    mlx_models.__path__ = []
    cache_module = ModuleType("mlx_lm.models.cache")
    cache_module.make_prompt_cache = lambda model: [FakeCache()]
    mlx_package = ModuleType("mlx")
    mlx_package.__path__ = []
    mlx_core = ModuleType("mlx.core")

    class FakeArray:
        def __init__(self, value: object) -> None:
            self.value = value

        def __getitem__(self, index: object) -> "FakeArray":
            return self

    mlx_core.array = FakeArray
    mlx_core.eval = lambda value: None

    def load(model_id: str, *, revision: str) -> tuple[FakeModel, FakeTokenizer]:
        loads.append((model_id, revision))
        return FakeModel(), tokenizer

    def stream_generate(
        model: object,
        actual_tokenizer: FakeTokenizer,
        prompt: list[int],
        **kwargs: Any,
    ) -> Iterator[SimpleNamespace]:
        generations.append(
            {
                "model": model,
                "tokenizer": actual_tokenizer,
                "prompt": prompt,
                **kwargs,
            }
        )
        return iter(
            [
                SimpleNamespace(
                    text=output,
                    prompt_tokens=len(prompt),
                    prompt_tps=50.0,
                    generation_tokens=20,
                    generation_tps=10.0,
                    peak_memory=3.2,
                )
            ]
        )

    def make_sampler(*, temp: float) -> float:
        return temp

    mlx_lm.load = load
    mlx_lm.models = mlx_models
    generate_module = ModuleType("mlx_lm.generate")
    generate_module.stream_generate = stream_generate
    sample_utils_module = ModuleType("mlx_lm.sample_utils")
    sample_utils_module.make_sampler = make_sampler
    monkeypatch.setitem(sys.modules, "mlx_lm", mlx_lm)
    monkeypatch.setitem(sys.modules, "mlx_lm.models", mlx_models)
    monkeypatch.setitem(sys.modules, "mlx_lm.models.cache", cache_module)
    monkeypatch.setitem(sys.modules, "mlx_lm.generate", generate_module)
    monkeypatch.setitem(
        sys.modules,
        "mlx_lm.sample_utils",
        sample_utils_module,
    )
    monkeypatch.setitem(sys.modules, "mlx", mlx_package)
    monkeypatch.setitem(sys.modules, "mlx.core", mlx_core)
    return tokenizer, loads, generations


def test_mlx_classifier_uses_pinned_runtime_and_parses_structured_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
        "confidence": 0.99,
    }
    tokenizer, loads, generations = _install_fake_mlx(
        monkeypatch,
        json.dumps(result, separators=(",", ":")),
    )
    classifier = MLXStructuredClassifier()
    message = {
        "sender": "jobs@example.com",
        "subject": "Assessment invitation",
        "body": (
            "Please complete the assessment.\n\n"
            "On recruiter@example.com wrote:\n"
            "> Older quoted update."
        ),
    }
    message_text = json.dumps(message, ensure_ascii=False)

    assert classifier.classify(message_text) == result
    assert loads == [(MLX_MODEL_ID, MLX_MODEL_REVISION)]
    prepared_message = {
        **message,
        "body": "Please complete the assessment.",
    }
    serialized_message = json.dumps(prepared_message, ensure_ascii=False)
    suffix_prompt_tokens = [
        ord(character) for character in f"\n{serialized_message}"
    ]
    assert generations[0]["prompt"] == suffix_prompt_tokens
    assert generations[0]["max_tokens"] == 128
    assert generations[0]["sampler"] == 0.0
    assert "prompt_cache" in generations[0]
    messages, template_options = tokenizer.calls[0]
    assert messages[1]["content"] == serialized_message
    assert messages[0]["content"] == COMPACT_SYSTEM_PROMPT
    assert "minified JSON object" in messages[0]["content"]
    assert "no Markdown fences" in messages[0]["content"]
    assert template_options["enable_thinking"] is False
    metrics = classifier.pop_inference_metrics()
    assert metrics is not None
    assert metrics.pop("prompt_cache_build_duration_ms") >= 0
    assert metrics == {
        "prompt_tokens": len(COMPACT_SYSTEM_PROMPT) + len(suffix_prompt_tokens),
        "prompt_tokens_processed": len(suffix_prompt_tokens),
        "cached_prompt_tokens": len(COMPACT_SYSTEM_PROMPT),
        "prompt_prefill_duration_ms": round(
            len(suffix_prompt_tokens) / 50.0 * 1000
        ),
        "generation_tokens": 20,
        "generation_duration_ms": 2000,
        "peak_memory_mb": 3200,
    }
    assert classifier.pop_inference_metrics() is None

    assert classifier.classify(message_text) == result
    assert len(loads) == 1
    assert len(generations) == 2
    model = generations[0]["model"]
    assert isinstance(model, FakeModel)
    assert model.cache_build_count == 1
    first_prompt_cache = generations[0]["prompt_cache"]
    second_prompt_cache = generations[1]["prompt_cache"]
    assert isinstance(first_prompt_cache, list)
    assert isinstance(second_prompt_cache, list)
    assert first_prompt_cache is not second_prompt_cache
    assert first_prompt_cache[0] is not second_prompt_cache[0]


def test_mlx_classifier_caps_body_and_preserves_sender_and_subject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
        "confidence": 0.99,
    }
    tokenizer, _, _ = _install_fake_mlx(
        monkeypatch,
        json.dumps(result, separators=(",", ":")),
    )
    message = {
        "sender": "Recruiting",
        "subject": "Application received",
        "body": "Current update " + "older message " * 80,
    }

    assert MLXStructuredClassifier().classify(json.dumps(message)) == result

    prompt_messages, _ = tokenizer.calls[0]
    prepared_message = json.loads(prompt_messages[1]["content"])
    assert prepared_message["sender"] == message["sender"]
    assert prepared_message["subject"] == message["subject"]
    assert prepared_message["body"].startswith("Current update")
    assert prepared_message["body"].endswith(
        "[older quoted history truncated]"
    )
    assert len(
        tokenizer.encode(prepared_message["body"], add_special_tokens=False)
    ) <= 512


def test_json_stream_stops_after_a_minified_object_closes() -> None:
    responses = [
        SimpleNamespace(text='{"company":"Example }'),
        SimpleNamespace(text=' Corp"}'),
        SimpleNamespace(text=" trailing output"),
    ]

    collected, output = collect_json_object_responses(iter(responses))

    assert collected == responses[:2]
    assert output == '{"company":"Example } Corp"}'
    assert json.loads(output) == {"company": "Example } Corp"}


@pytest.mark.parametrize("suffix", [" trailing output", "\n```"])
def test_json_stream_preserves_trailing_content_for_rejection(
    suffix: str,
) -> None:
    response = SimpleNamespace(text='{"company":"Example"}' + suffix)
    later_response = SimpleNamespace(text="not consumed")

    collected, output = collect_json_object_responses(
        iter([response, later_response])
    )

    assert collected == [response]
    assert output == response.text
    with pytest.raises(json.JSONDecodeError):
        json.loads(output)


def test_mlx_classifier_rejects_trailing_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "is_recruiting_related": True,
        "company": "Example Corp",
        "role": "Software Engineering Intern",
        "internship_period": "Summer 2027",
        "event_type": "application_received",
        "interview_round": None,
        "confidence": 0.99,
    }
    message = {
        "sender": "jobs@example.com",
        "subject": "Application received",
        "body": "We received your application.",
    }
    _install_fake_mlx(
        monkeypatch,
        json.dumps(result, separators=(",", ":")) + " unexpected text",
    )

    assert MLXStructuredClassifier().classify(json.dumps(message)) is None


def test_mlx_classifier_returns_invalid_json_as_an_invalid_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mlx(monkeypatch, "not json")
    classifier = MLXStructuredClassifier()

    assert classifier.classify("email text") is None


def test_mlx_classifier_reports_missing_optional_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "mlx_lm", None)
    classifier = MLXStructuredClassifier()

    with pytest.raises(LLMAdapterError, match="mlx_dependency_missing"):
        classifier.classify("email text")


def test_mlx_classifier_rejects_empty_input_before_loading_model() -> None:
    classifier = MLXStructuredClassifier()

    with pytest.raises(LLMAdapterError, match="message_content_invalid"):
        classifier.classify("  ")
