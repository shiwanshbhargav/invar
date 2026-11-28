"""Tests for VerificationEngine self-healing, drift detection, and backend strategy."""

import pytest

from invar.backends.lean_backend import LeanBackend
from invar.backends.z3_backend import Z3Backend
from invar.engine import VerificationEngine
from invar.models import TokenUsage, VerificationStatus, Z3Translation
from invar.parser import parse_source


class _SequencedTranslator:
    """Deterministic fake translator yielding scripted Z3Translation attempts."""

    def __init__(self, responses: list[tuple[Z3Translation, TokenUsage]]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, str]] = []

    def translate(self, spec):
        self.calls.append(("translate", ""))
        return self._responses[len(self.calls) - 1]

    def repair(self, spec, previous_script, error_feedback, previous_check_expr=None):
        self.calls.append(("repair", error_feedback))
        return self._responses[len(self.calls) - 1]


def test_self_healing_recovers_from_syntax_and_translation_drift() -> None:
    source = '''def clamp_fee(amount: int) -> int:
    """Compute fee.

    Preconditions:
        - amount >= 0
    Invariants:
        - result >= 0
    """
    if amount == 7:
        return -1
    return amount * 2
'''
    spec = parse_source(source)[0]

    bad_syntax = Z3Translation(
        mode="single",
        explanation="broken syntax",
        z3_script="import z3\ns = z3.Solver(\n",
        python_check_expr="call_0_result >= 0",
    )
    drifted_script = Z3Translation(
        mode="single",
        explanation="wrong model claims amount=5 gives -1",
        z3_script="""import json
import z3

amount = z3.Int("amount")
res = z3.Int("res")
s = z3.Solver()
s.add(amount == 5, res == -1)
s.add(z3.Not(res >= 0))
assert s.check() == z3.sat
m = s.model()
print(json.dumps({
    "status": "DISPROVED",
    "mode": "single",
    "calls": [{"inputs": {"amount": {"type": "int", "value": str(m[amount].as_long())}}, "expected_outputs": {"return": {"type": "int", "value": str(m[res].as_long())}}}],
    "violated_invariant": "result >= 0",
    "reason": None,
}))
""",
        python_check_expr="call_0_result >= 0",
    )
    accurate_script = Z3Translation(
        mode="single",
        explanation="exact z3 model",
        z3_script="""import json
import z3

amount = z3.Int("amount")
res = z3.If(amount == 7, -1, amount * 2)
s = z3.Solver()
s.add(amount >= 0)
s.add(z3.Not(res >= 0))
if s.check() == z3.sat:
    m = s.model()
    print(json.dumps({
        "status": "DISPROVED",
        "mode": "single",
        "calls": [{"inputs": {"amount": {"type": "int", "value": str(m.eval(amount, model_completion=True).as_long())}}, "expected_outputs": {"return": {"type": "int", "value": str(m.eval(res, model_completion=True).as_long())}}}],
        "violated_invariant": "result >= 0",
        "reason": None,
    }))
""",
        python_check_expr="call_0_result >= 0",
    )

    translator = _SequencedTranslator(
        [
            (bad_syntax, TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)),
            (drifted_script, TokenUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30)),
            (accurate_script, TokenUsage(prompt_tokens=25, completion_tokens=15, total_tokens=40)),
        ]
    )
    engine = VerificationEngine(translator=translator, max_retries=4)
    result = engine.verify_spec(spec)

    assert result.status == VerificationStatus.DISPROVED
    assert result.attempts == 3
    assert result.token_usage.total_tokens == 85
    assert result.sanity_check is not None
    assert result.sanity_check.confirmed is True
    assert result.calls[0].inputs["amount"].value == "7"
    assert "SyntaxError" in translator.calls[1][1]
    assert "Translation drift" in translator.calls[2][1]


def test_engine_returns_error_after_exhausting_retries() -> None:
    source = '''def f(x: int) -> int:
    """Invariants:
        - result >= 0
    """
    return x
'''
    spec = parse_source(source)[0]
    bad = Z3Translation(
        mode="single",
        explanation="forbidden import",
        z3_script="import os\nprint(os.name)",
        python_check_expr="call_0_result >= 0",
    )
    translator = _SequencedTranslator(
        [(bad, TokenUsage(total_tokens=10)) for _ in range(4)]
    )
    engine = VerificationEngine(translator=translator, max_retries=4)
    result = engine.verify_spec(spec)

    assert result.status == VerificationStatus.ERROR
    assert result.attempts == 4
    assert "Disallowed import" in (result.error_message or "")


def test_z3_backend_strategy_direct_and_lean_stub() -> None:
    proved_translation = Z3Translation(
        mode="single",
        explanation="exact proof",
        z3_script="""import json
import z3

x = z3.Int("x")
s = z3.Solver()
s.add(x >= 1)
s.add(z3.Not(x * x >= 1))
if s.check() == z3.unsat:
    print(json.dumps({"status": "PROVED", "mode": "single", "calls": [], "violated_invariant": None, "reason": None}))
""",
        python_check_expr="call_0_result >= 1",
    )
    translator = _SequencedTranslator(
        [(proved_translation, TokenUsage(prompt_tokens=12, completion_tokens=8, total_tokens=20))]
    )
    backend = Z3Backend(translator=translator)
    result = backend.verify("def sq(x: int) -> int:\n    return x * x\n", ["result >= 1"], preconditions=["x >= 1"])
    assert result.status == VerificationStatus.PROVED
    assert result.backend == "z3"

    with pytest.raises(NotImplementedError, match="v2"):
        LeanBackend().verify("def sq(x: int) -> int:\n    return x * x\n", ["result >= 1"])


def test_engine_fails_fast_on_non_retryable_quota_error() -> None:
    source = '''def f(x: int) -> int:
    """Invariants:
        - result >= 0
    """
    return x
'''
    spec = parse_source(source)[0]

    class _QuotaTranslator:
        def __init__(self) -> None:
            self.calls = 0

        def translate(self, _spec):
            self.calls += 1
            raise RuntimeError(
                "429 RESOURCE_EXHAUSTED. GenerateRequestsPerDayPerProjectPerModel-FreeTier limit: 0"
            )

        def repair(self, *_args, **_kwargs):
            raise AssertionError("Should not call repair() when initial translation failed.")

    translator = _QuotaTranslator()
    engine = VerificationEngine(translator=translator, max_retries=4)
    result = engine.verify_spec(spec)

    assert result.status == VerificationStatus.ERROR
    assert result.attempts == 1
    assert translator.calls == 1

