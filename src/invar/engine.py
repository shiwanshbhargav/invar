"""Verification engine orchestrating self-healing Z3 proofs and Python sanity checks."""

from __future__ import annotations

import ast
import importlib.util
import sys
import uuid
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Literal

from invar.backends.z3_backend import Z3Backend
from invar.models import (
    CounterexampleCall,
    FunctionSpec,
    SanityCheckResult,
    TokenUsage,
    TypedValue,
    VerificationResult,
    VerificationStatus,
)
from invar.parser import parse_file

_ALLOWED_CHECK_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Subscript,
    ast.Slice,
    ast.Constant,
    ast.Name,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.Set,
    ast.And,
    ast.Or,
    ast.Not,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Is,
    ast.IsNot,
    ast.In,
    ast.NotIn,
    ast.Load,
)
_ALLOWED_CHECK_FUNCS = frozenset(
    {
        "sum",
        "abs",
        "min",
        "max",
        "len",
        "all",
        "any",
        "int",
        "float",
        "bool",
        "str",
        "Fraction",
        "Decimal",
        "round",
    }
)
_ALLOWED_CHECK_VARS = frozenset(
    {"call_0_args", "call_0_result", "call_1_args", "call_1_result"}
)


def validate_python_check_expr(expr: str) -> str | None:
    """Validate that a generated Python invariant check expression is safe to evaluate."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        return f"Invalid python_check_expr syntax: {exc.msg}"

    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_CHECK_NODES):
            return f"Disallowed AST node '{type(node).__name__}' in python_check_expr."
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_CHECK_FUNCS:
                return "Disallowed function call in python_check_expr."
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in _ALLOWED_CHECK_FUNCS and node.id not in _ALLOWED_CHECK_VARS:
                return f"Unknown identifier '{node.id}' in python_check_expr."
    return None


def evaluate_python_check_expr(expr: str, scope: dict[str, Any]) -> bool:
    """Safely evaluate a validated Python invariant check expression."""
    error = validate_python_check_expr(expr)
    if error is not None:
        raise ValueError(error)

    safe_globals: dict[str, Any] = {
        "__builtins__": {},
        "sum": sum,
        "abs": abs,
        "min": min,
        "max": max,
        "len": len,
        "all": all,
        "any": any,
        "int": int,
        "float": float,
        "bool": bool,
        "str": str,
        "Fraction": Fraction,
        "Decimal": Decimal,
        "round": round,
    }
    compiled = compile(ast.parse(expr, mode="eval"), "<invar-check>", "eval")
    return bool(eval(compiled, safe_globals, scope))


def coerce_typed_value(tv: TypedValue, annotation: str | None = None) -> Any:
    """Convert a serialized Z3 TypedValue into a native Python value."""
    if tv.type == "int":
        val = int(tv.value)
        if annotation and "float" in annotation and "int" not in annotation:
            return float(val)
        if annotation and "Decimal" in annotation:
            return Decimal(val)
        if annotation and "Fraction" in annotation:
            return Fraction(val)
        return val

    if tv.type == "bool":
        if isinstance(tv.value, bool):
            return tv.value
        if isinstance(tv.value, str):
            return tv.value.strip().lower() == "true"
        return bool(tv.value)

    if tv.type == "str":
        return str(tv.value)

    frac = Fraction(str(tv.value))
    if annotation and "Decimal" in annotation:
        return Decimal(frac.numerator) / Decimal(frac.denominator)
    if annotation and "float" in annotation:
        return float(frac)
    if annotation and "int" in annotation and "float" not in annotation:
        if frac.denominator != 1:
            raise ValueError(
                f"Expected exact integer for parameter annotated '{annotation}', got {frac}."
            )
        return frac.numerator
    return frac


def _values_match(actual: Any, expected_tv: TypedValue) -> bool:
    """Compare a real Python return value against a Z3 expected output TypedValue."""
    if expected_tv.type == "bool":
        return bool(actual) is bool(coerce_typed_value(expected_tv))
    if expected_tv.type == "str":
        return str(actual) == str(expected_tv.value)
    if expected_tv.type == "int":
        expected_int = int(expected_tv.value)
        if isinstance(actual, bool):
            return False
        if isinstance(actual, (int, Fraction, Decimal)):
            return actual == expected_int
        if isinstance(actual, float):
            return abs(actual - expected_int) <= 1e-9
        return actual == expected_int

    expected_frac = Fraction(str(expected_tv.value))
    if isinstance(actual, Fraction):
        return actual == expected_frac
    if isinstance(actual, Decimal):
        return Fraction(actual) == expected_frac
    if isinstance(actual, int) and not isinstance(actual, bool):
        return Fraction(actual) == expected_frac
    if isinstance(actual, float):
        return abs(actual - float(expected_frac)) <= 1e-9
    return False


def _compare_outputs(actual: Any, expected_outputs: dict[str, TypedValue]) -> str | None:
    """Check whether Python's actual output agrees with Z3's expected_outputs."""
    if not expected_outputs:
        return None

    if "return" in expected_outputs:
        expected_tv = expected_outputs["return"]
        if not _values_match(actual, expected_tv):
            return (
                f"Python returned {actual!r}, whereas Z3 modeled {expected_tv.value!r} "
                f"({expected_tv.type})."
            )
        return None

    indexed_keys = sorted(
        (key for key in expected_outputs if key.startswith("return_")),
        key=lambda k: int(k.split("_", 1)[1]),
    )
    if indexed_keys:
        if not isinstance(actual, (tuple, list)):
            return f"Expected tuple/list return matching {indexed_keys}, got {actual!r}."
        if len(actual) != len(indexed_keys):
            return (
                f"Return tuple length mismatch: Python returned {len(actual)} items, "
                f"Z3 modeled {len(indexed_keys)} items."
            )
        for idx, key in enumerate(indexed_keys):
            expected_tv = expected_outputs[key]
            if not _values_match(actual[idx], expected_tv):
                return (
                    f"Output element {idx} mismatch: Python returned {actual[idx]!r}, "
                    f"whereas Z3 modeled {expected_tv.value!r} ({expected_tv.type})."
                )
    return None


def _load_target_callable(spec: FunctionSpec) -> Callable[..., Any]:
    """Load the live Python target function from disk or from source text."""
    if spec.file_path:
        path = Path(spec.file_path).resolve()
        if path.exists():
            parent_dir = str(path.parent)
            added_to_path = False
            if parent_dir not in sys.path:
                sys.path.insert(0, parent_dir)
                added_to_path = True
            mod_name = f"_invar_target_{uuid.uuid4().hex}"
            try:
                module_spec = importlib.util.spec_from_file_location(mod_name, path)
                if module_spec is None or module_spec.loader is None:
                    raise ImportError(f"Could not load Python module from {path}")
                module = importlib.util.module_from_spec(module_spec)
                module_spec.loader.exec_module(module)
                fn = getattr(module, spec.name, None)
                if callable(fn):
                    return fn
            finally:
                if added_to_path and parent_dir in sys.path:
                    sys.path.remove(parent_dir)

    namespace: dict[str, Any] = {
        "Fraction": Fraction,
        "Decimal": Decimal,
        "Literal": Literal,
        "Any": Any,
    }
    exec(compile(spec.source, "<invar-target>", "exec"), namespace)
    fn = namespace.get(spec.name)
    if not callable(fn):
        raise ValueError(f"Target function '{spec.name}' could not be loaded.")
    return fn


def run_sanity_check(
    spec: FunctionSpec,
    calls: list[CounterexampleCall],
    python_check_expr: str,
) -> SanityCheckResult:
    """Execute Z3's counterexample inputs on the real Python function to verify no drift."""
    try:
        fn = _load_target_callable(spec)
    except Exception as exc:
        return SanityCheckResult(
            executed=False,
            confirmed=False,
            error=f"Failed to load target Python function '{spec.name}': {exc}",
        )

    param_annotations = {param.name: param.annotation for param in spec.params}
    scope: dict[str, Any] = {}
    actual_outputs: list[Any] = []

    for idx, call in enumerate(calls):
        try:
            coerced_args = {
                arg_name: coerce_typed_value(tv, param_annotations.get(arg_name))
                for arg_name, tv in call.inputs.items()
            }
        except Exception as exc:
            return SanityCheckResult(
                executed=False,
                confirmed=False,
                mismatch_reason=f"Counterexample type coercion failed for call {idx}: {exc}",
            )

        try:
            actual_result = fn(**coerced_args)
        except Exception as exc:
            return SanityCheckResult(
                executed=True,
                confirmed=False,
                actual_outputs=actual_outputs,
                mismatch_reason=(
                    f"Real Python function raised {type(exc).__name__}({exc}) on call {idx} "
                    f"with args {coerced_args!r}."
                ),
                error=f"{type(exc).__name__}: {exc}",
            )

        actual_outputs.append(actual_result)
        scope[f"call_{idx}_args"] = coerced_args
        scope[f"call_{idx}_result"] = actual_result

        output_mismatch = _compare_outputs(actual_result, call.expected_outputs)
        if output_mismatch is not None:
            return SanityCheckResult(
                executed=True,
                confirmed=False,
                actual_outputs=actual_outputs,
                mismatch_reason=f"Translation drift on call {idx}: {output_mismatch}",
            )

    try:
        invariant_holds = evaluate_python_check_expr(python_check_expr, scope)
    except Exception as exc:
        return SanityCheckResult(
            executed=True,
            confirmed=False,
            actual_outputs=actual_outputs,
            mismatch_reason=f"Failed evaluating python_check_expr '{python_check_expr}': {exc}",
            error=str(exc),
        )

    if invariant_holds:
        return SanityCheckResult(
            executed=True,
            confirmed=False,
            actual_outputs=actual_outputs,
            mismatch_reason=(
                "Translation drift: Z3 reported DISPROVED, but the real Python function "
                f"returned {actual_outputs!r} where `python_check_expr` ({python_check_expr}) "
                "evaluated to True (no violation in Python)."
            ),
        )

    return SanityCheckResult(
        executed=True,
        confirmed=True,
        actual_outputs=actual_outputs,
    )


def _is_non_retryable_translator_error(exc: Exception) -> bool:
    """Return True when an LLM API error is permanent (auth, bad model, zero quota)."""
    msg = str(exc)
    if "GEMINI_API_KEY is not set" in msg:
        return True
    if any(code in msg for code in ("400 INVALID_ARGUMENT", "401 ", "403 ", "404 NOT_FOUND")):
        return True
    if "RESOURCE_EXHAUSTED" in msg and "limit: 0" in msg:
        return True
    return False


class VerificationEngine:
    """Drives the self-healing translation, solver execution, and sanity validation loop."""

    def __init__(
        self,
        *,
        backend: Z3Backend | None = None,
        translator: Any | None = None,
        max_retries: int = 4,
    ) -> None:
        self.backend = backend or Z3Backend(translator=translator, max_retries=max_retries)
        self._translator = translator
        self.max_retries = max_retries

    @property
    def translator(self) -> Any:
        if self._translator is not None:
            return self._translator
        return self.backend.translator

    def verify_spec(self, spec: FunctionSpec) -> VerificationResult:
        """Verify a single FunctionSpec with up to ``max_retries`` self-healing attempts."""
        total_usage = TokenUsage()
        last_script = ""
        last_error = "Verification did not run."
        last_expr: str | None = None
        attempts_used = 0

        for attempt in range(1, self.max_retries + 1):
            attempts_used = attempt
            try:
                if not last_script:
                    translation, usage = self.translator.translate(spec)
                else:
                    translation, usage = self.translator.repair(
                        spec, last_script, last_error, last_expr
                    )
            except Exception as exc:
                last_error = f"Translator error on attempt {attempt}: {exc}"
                if _is_non_retryable_translator_error(exc):
                    break
                continue

            total_usage.add(usage)
            last_script = translation.z3_script
            last_expr = translation.python_check_expr

            expr_error = validate_python_check_expr(translation.python_check_expr)
            if expr_error is not None:
                last_error = expr_error
                continue

            runner_res = self.backend.run_script(translation.z3_script)
            if runner_res.exit_code != 0 or runner_res.parsed_output is None:
                last_error = runner_res.stderr or (
                    f"Z3 runner failed with exit code {runner_res.exit_code}."
                )
                continue

            payload = runner_res.parsed_output
            status = payload["status"]

            if status == "PROVED":
                return VerificationResult(
                    func_name=spec.name,
                    status=VerificationStatus.PROVED,
                    backend=self.backend.name,
                    mode=translation.mode,
                    python_check_expr=translation.python_check_expr,
                    proof_script=translation.z3_script,
                    attempts=attempt,
                    token_usage=total_usage,
                )

            if status == "DISPROVED":
                try:
                    calls = [
                        CounterexampleCall.model_validate(item)
                        for item in payload.get("calls", [])
                    ]
                except Exception as exc:
                    last_error = f"Malformed counterexample 'calls' payload: {exc}"
                    continue

                sanity = run_sanity_check(spec, calls, translation.python_check_expr)
                if not sanity.confirmed:
                    last_error = sanity.mismatch_reason or sanity.error or (
                        "Counterexample did not reproduce in real Python."
                    )
                    continue

                return VerificationResult(
                    func_name=spec.name,
                    status=VerificationStatus.DISPROVED,
                    backend=self.backend.name,
                    mode=payload.get("mode", translation.mode),
                    calls=calls,
                    violated_invariant=payload.get("violated_invariant")
                    or "; ".join(spec.invariants),
                    python_check_expr=translation.python_check_expr,
                    sanity_check=sanity,
                    proof_script=translation.z3_script,
                    attempts=attempt,
                    token_usage=total_usage,
                )

            last_error = f"Unexpected Z3 status '{status}'."

        return VerificationResult(
            func_name=spec.name,
            status=VerificationStatus.ERROR,
            backend=self.backend.name,
            proof_script=last_script or None,
            python_check_expr=last_expr,
            attempts=attempts_used,
            token_usage=total_usage,
            error_message=last_error,
        )

    def verify_file(
        self,
        file_path: str | Path,
        *,
        func_name: str | None = None,
        spec_path: str | Path | None = None,
    ) -> list[VerificationResult]:
        """Parse a Python file and verify all matching functions."""
        specs = parse_file(file_path, func_name=func_name, spec_path=spec_path)
        return [self.verify_spec(spec) for spec in specs]
