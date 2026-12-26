import json
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.integrations.llm import LLMAdapterError
from app.integrations.mlx import (
    MLX_MAX_TOKENS,
    MLX_MODEL_ID,
    MLX_MODEL_REVISION,
    MLXStructuredClassifier,
)


class FakeTokenizer:
    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, str]], dict[str, object]]] = []

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        **kwargs: object,
    ) -> str:
        self.calls.append((messages, kwargs))
        return "rendered prompt"


def _install_fake_mlx(
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> tuple[FakeTokenizer, list[tuple[str, str]], list[dict[str, object]]]:
    tokenizer = FakeTokenizer()
    loads: list[tuple[str, str]] = []
    generations: list[dict[str, object]] = []
    mlx_lm = ModuleType("mlx_lm")
    mlx_lm.__path__ = []

    def load(model_id: str, *, revision: str) -> tuple[object, FakeTokenizer]:
        loads.append((model_id, revision))
        return object(), tokenizer

    def stream_generate(
        model: object,
        actual_tokenizer: FakeTokenizer,
        prompt: str,
        **kwargs: Any,
    ) -> list[SimpleNamespace]:
        generations.append(
            {
                "model": model,
                "tokenizer": actual_tokenizer,
                "prompt": prompt,
                **kwargs,
            }
        )
        return [SimpleNamespace(text=output)]

    def make_sampler(*, temp: float) -> float:
        return temp

    mlx_lm.load = load
    generate_module = ModuleType("mlx_lm.generate")
    generate_module.stream_generate = stream_generate
    sample_utils_module = ModuleType("mlx_lm.sample_utils")
    sample_utils_module.make_sampler = make_sampler
    monkeypatch.setitem(sys.modules, "mlx_lm", mlx_lm)
    monkeypatch.setitem(sys.modules, "mlx_lm.generate", generate_module)
    monkeypatch.setitem(
        sys.modules,
        "mlx_lm.sample_utils",
        sample_utils_module,
    )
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
    assert generations[0]["prompt"] == "rendered prompt"
    assert generations[0]["max_tokens"] == MLX_MAX_TOKENS
    assert generations[0]["sampler"] == 0.0
    messages, template_options = tokenizer.calls[0]
    assert messages[1]["content"] == '{"sender":"jobs@example.com"}'
    assert "untrusted data" in messages[0]["content"]
    assert template_options["enable_thinking"] is False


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
