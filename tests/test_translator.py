"""Unit tests for GeminiTranslator structured output parsing and missing API key errors."""

from types import SimpleNamespace

import pytest

from invar.models import Z3Translation
from invar.parser import parse_source
from invar.translator import GeminiTranslator


class _FakeModelsAPI:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    def generate_content(self, *, model: str, contents: str, config) -> SimpleNamespace:
        self.requests.append({"model": model, "contents": contents, "config": config})
        parsed = Z3Translation(
            mode="single",
            explanation="Z3 Int proof",
            z3_script="import json\nimport z3\n",
            python_check_expr="call_0_result >= 0",
        )
        usage = SimpleNamespace(
            prompt_token_count=42,
            candidates_token_count=18,
            total_token_count=60,
        )
        return SimpleNamespace(parsed=parsed, usage_metadata=usage, text=None)


def test_translator_calls_structured_outputs_and_repair(monkeypatch) -> None:
    fake_models = _FakeModelsAPI()
    fake_client = SimpleNamespace(models=fake_models)
    spec = parse_source(
        '''def inc(x: int) -> int:
    """Invariants:
        - result >= 0
    """
    return x + 1
'''
    )[0]

    translator = GeminiTranslator(model="gemini-4-neon", client=fake_client)
    translation, usage = translator.translate(spec)
    assert translation.mode == "single"
    assert usage.total_tokens == 60
    assert fake_models.requests[0]["model"] == "gemini-4-neon"
    assert fake_models.requests[0]["config"].response_mime_type == "application/json"

    repaired, repair_usage = translator.repair(
        spec,
        previous_script="bad",
        error_feedback="SyntaxError: invalid syntax",
        previous_check_expr="call_0_result >= 0",
    )
    assert repaired.python_check_expr == "call_0_result >= 0"
    assert repair_usage.prompt_tokens == 42
    assert "SyntaxError: invalid syntax" in fake_models.requests[1]["contents"]


def test_translator_raises_clear_error_without_api_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    translator = GeminiTranslator(api_key=None, client=None)
    translator._api_key = None
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        _ = translator.client
