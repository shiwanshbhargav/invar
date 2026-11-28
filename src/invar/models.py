"""Core data models and contracts for invar."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class VerificationStatus(str, Enum):
    """Final verdict for a formal verification run."""

    PROVED = "PROVED"
    DISPROVED = "DISPROVED"
    ERROR = "ERROR"


class ParameterSpec(BaseModel):
    """Extracted function parameter name and optional type annotation."""

    name: str
    annotation: str | None = None


class FunctionSpec(BaseModel):
    """Parsed target Python function together with preconditions and invariants."""

    name: str
    file_path: str | None = None
    source: str
    params: list[ParameterSpec] = Field(default_factory=list)
    return_type: str | None = None
    preconditions: list[str] = Field(default_factory=list)
    invariants: list[str] = Field(default_factory=list)
    lineno: int = 1


class TypedValue(BaseModel):
    """Exact typed value serialized from a Z3 model without float precision loss."""

    type: Literal["int", "rational", "bool", "str"]
    value: str | int | bool


class CounterexampleCall(BaseModel):
    """Single function call inputs and Z3-predicted outputs for a counterexample."""

    inputs: dict[str, TypedValue]
    expected_outputs: dict[str, TypedValue] = Field(default_factory=dict)


class Z3Translation(BaseModel):
    """Structured output returned by Gemini for formalizing a function into Z3."""

    mode: Literal["single", "relational"] = "single"
    explanation: str
    z3_script: str
    python_check_expr: str


class TokenUsage(BaseModel):
    """Cumulative LLM token accounting across verification attempts."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: TokenUsage) -> None:
        """Accumulate token counts from another attempt."""
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.total_tokens += other.total_tokens


class RunnerResult(BaseModel):
    """Outcome of running a generated Z3 script in the isolated sandbox."""

    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_ms: float = 0.0
    parsed_output: dict[str, Any] | None = None
    security_error: str | None = None


class SanityCheckResult(BaseModel):
    """Validation result from running Z3 counterexamples on the real Python code."""

    executed: bool = False
    confirmed: bool = False
    actual_outputs: list[Any] = Field(default_factory=list)
    mismatch_reason: str | None = None
    error: str | None = None


class VerificationResult(BaseModel):
    """Full result returned by a formal verification backend or engine."""

    func_name: str
    status: VerificationStatus
    backend: str
    mode: Literal["single", "relational"] = "single"
    calls: list[CounterexampleCall] = Field(default_factory=list)
    violated_invariant: str | None = None
    python_check_expr: str | None = None
    sanity_check: SanityCheckResult | None = None
    proof_script: str | None = None
    attempts: int = 1
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    error_message: str | None = None
