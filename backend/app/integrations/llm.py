from typing import Protocol, TypedDict, runtime_checkable


class LLMAdapterError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class StructuredClassifier(Protocol):
    def classify(self, message_text: str) -> object: ...


class ClassifierInferenceMetrics(TypedDict):
    prompt_tokens: int
    prompt_tokens_processed: int
    cached_prompt_tokens: int
    prompt_prefill_duration_ms: int
    prompt_cache_build_duration_ms: int
    generation_tokens: int
    generation_duration_ms: int
    peak_memory_mb: int


@runtime_checkable
class ClassifierPerformanceReporter(Protocol):
    def pop_inference_metrics(self) -> ClassifierInferenceMetrics | None: ...
