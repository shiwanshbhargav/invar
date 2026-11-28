"""v1 Z3 SMT solver backend using exact Int/Real/Bool arithmetic."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from invar.backends.base import VerifierBackend
from invar.models import FunctionSpec, RunnerResult, VerificationResult
from invar.parser import parse_source
from invar.runner import SandboxRunner

if TYPE_CHECKING:
    from invar.translator import GeminiTranslator

_VALID_Z3_STATUSES = frozenset({"PROVED", "DISPROVED", "UNKNOWN"})


class Z3Backend(VerifierBackend):
    """Formal verifier backend powered by z3-solver in a sandboxed subprocess."""

    name = "z3"

    def __init__(
        self,
        *,
        runner: SandboxRunner | None = None,
        translator: GeminiTranslator | Any | None = None,
        model: str | None = None,
        timeout: float = 15.0,
        max_retries: int = 4,
    ) -> None:
        self.runner = runner or SandboxRunner()
        self._translator = translator
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries

    @property
    def translator(self) -> Any:
        """Lazily construct the Gemini translator only when translation is needed."""
        if self._translator is None:
            from invar.translator import GeminiTranslator

            self._translator = GeminiTranslator(model=self.model)
        return self._translator

    def run_script(self, script: str) -> RunnerResult:
        """Execute a generated Z3 script and validate its JSON contract output."""
        result = self.runner.run(script, timeout=self.timeout)
        if result.security_error or result.timed_out or result.exit_code != 0:
            return result

        parsed = result.parsed_output
        if not isinstance(parsed, dict):
            contract_err = (
                "Z3 script exited with code 0 but did not print a valid JSON object "
                f"on stdout.\nStdout was:\n{result.stdout}"
            )
            return result.model_copy(
                update={
                    "exit_code": 1,
                    "stderr": f"{result.stderr}\n{contract_err}".strip(),
                    "parsed_output": None,
                }
            )

        status = parsed.get("status")
        if status not in _VALID_Z3_STATUSES:
            contract_err = (
                f"Invalid Z3 JSON status '{status}'. Expected one of: "
                f"{', '.join(sorted(_VALID_Z3_STATUSES))}."
            )
            return result.model_copy(
                update={
                    "exit_code": 1,
                    "stderr": f"{result.stderr}\n{contract_err}".strip(),
                    "parsed_output": None,
                }
            )

        if status == "DISPROVED" and not parsed.get("calls"):
            contract_err = (
                "Z3 script reported status='DISPROVED' without any counterexample 'calls'."
            )
            return result.model_copy(
                update={
                    "exit_code": 1,
                    "stderr": f"{result.stderr}\n{contract_err}".strip(),
                    "parsed_output": None,
                }
            )

        if status == "UNKNOWN":
            reason = parsed.get("reason") or "Solver returned z3.unknown"
            return result.model_copy(
                update={
                    "exit_code": 1,
                    "stderr": f"{result.stderr}\nZ3 solver returned UNKNOWN: {reason}".strip(),
                }
            )

        return result

    def verify(
        self,
        func_source: str,
        invariants: list[str],
        *,
        preconditions: list[str] | None = None,
        func_name: str | None = None,
        file_path: str | None = None,
    ) -> VerificationResult:
        """Verify invariants for a Python function source string using Z3."""
        from invar.engine import VerificationEngine

        spec_override = None
        if func_name is not None:
            spec_override = {
                func_name: {
                    "preconditions": preconditions or [],
                    "invariants": invariants,
                }
            }

        specs = parse_source(
            func_source,
            file_path=file_path,
            func_name=func_name,
            spec_data=spec_override,
            require_invariants=False,
        )
        target_spec: FunctionSpec = specs[0]
        if preconditions:
            target_spec = target_spec.model_copy(update={"preconditions": list(preconditions)})
        if invariants:
            target_spec = target_spec.model_copy(update={"invariants": list(invariants)})

        engine = VerificationEngine(
            backend=self,
            translator=self.translator,
            max_retries=self.max_retries,
        )
        return engine.verify_spec(target_spec)
