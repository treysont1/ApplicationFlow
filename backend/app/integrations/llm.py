from typing import Protocol


class LLMAdapterError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class StructuredClassifier(Protocol):
    def classify(self, message_text: str) -> object: ...
