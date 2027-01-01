import json
import sys
from collections.abc import Iterator
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.integrations.llm import LLMAdapterError
from app.integrations.mlx import (
    MLX_MAX_TOKENS,
    MLX_MODEL_ID,
    MLX_MODEL_REVISION,
    SYSTEM_PROMPT,
    MLXStructuredClassifier,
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
        json.dumps(result),
    )
    classifier = MLXStructuredClassifier()

    assert classifier.classify('{"sender":"jobs@example.com"}') == result
    assert loads == [(MLX_MODEL_ID, MLX_MODEL_REVISION)]
    suffix_prompt_tokens = [
        ord(character) for character in '\n{"sender":"jobs@example.com"}'
    ]
    assert generations[0]["prompt"] == suffix_prompt_tokens
    assert generations[0]["max_tokens"] == MLX_MAX_TOKENS
    assert generations[0]["sampler"] == 0.0
    assert "prompt_cache" in generations[0]
    messages, template_options = tokenizer.calls[0]
    assert messages[1]["content"] == '{"sender":"jobs@example.com"}'
    assert "untrusted data" in messages[0]["content"]
    assert template_options["enable_thinking"] is False
    metrics = classifier.pop_inference_metrics()
    assert metrics is not None
    assert metrics.pop("prompt_cache_build_duration_ms") >= 0
    assert metrics == {
        "prompt_tokens": len(SYSTEM_PROMPT) + len(suffix_prompt_tokens),
        "prompt_tokens_processed": len(suffix_prompt_tokens),
        "cached_prompt_tokens": len(SYSTEM_PROMPT),
        "prompt_prefill_duration_ms": round(
            len(suffix_prompt_tokens) / 50.0 * 1000
        ),
        "generation_tokens": 20,
        "generation_duration_ms": 2000,
        "peak_memory_mb": 3200,
    }
    assert classifier.pop_inference_metrics() is None

    assert classifier.classify('{"sender":"jobs@example.com"}') == result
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
