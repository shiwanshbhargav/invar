"""Gemini API translator converting Python functions and invariants into Z3 scripts."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types

from invar.models import FunctionSpec, TokenUsage, Z3Translation

DEFAULT_MODEL = "gemini-4-neon"

SYSTEM_PROMPT = """You are an expert formal verification engineer translating Python functions and plain-English invariants into exact Z3 Python verification scripts.

STRICT RULES FOR EVERY GENERATED `z3_script`:
1. Allowed imports ONLY: `z3`, `json`, and `fractions`. Do NOT import any other module.
2. Exact arithmetic ONLY:
   - Map `int` parameters to `z3.Int(name)`.
   - Map `Decimal`, `Fraction`, or `float` parameters to `z3.Real(name)`.
   - Map `bool` parameters to `z3.Bool(name)`.
   - Map finite string/enum parameters (such as role or action names) to bounded `z3.Int(name)` constants (0, 1, 2, ...) inside Z3, and convert them back to `"type": "str"` in JSON output.
   - NEVER use `z3.FP`, `z3.FPSort`, `fp*`, or raw Python float literals in Z3 constraints. Encode fractional constants using `z3.Q(num, den)` or exact ratios like `x * 18 / 100`.
   - Note: For `z3.Int` variable `x >= 0` and positive integer divisor `d > 0`, Z3's `x / d` performs exact integer floor division matching Python's `x // d`.
3. Negation-for-proof rule:
   - Create `s = z3.Solver()`.
   - Add every precondition with `s.add(...)`.
   - Combine all invariants with `z3.And(...)` and add the NEGATION: `s.add(z3.Not(z3.And(...)))`.
   - For relational properties across two calls (such as monotonicity: `x1 < x2 => f(x1) <= f(x2)`), set `mode = "relational"` and create two sets of symbolic inputs (`call_0` and `call_1`), constrain both to satisfy preconditions plus the relational premise, and negate the relational invariant.
4. Exact stdout JSON contract:
   The final line printed to stdout by `z3_script` MUST be `print(json.dumps(payload))` with this schema:
   - When `s.check() == z3.unsat`:
     `{"status": "PROVED", "mode": mode, "calls": [], "violated_invariant": null, "reason": null}`
   - When `s.check() == z3.sat`:
     Extract values from `m = s.model()` using `m.eval(var, model_completion=True)` and output:
     ```json
     {
       "status": "DISPROVED",
       "mode": "single" | "relational",
       "calls": [
         {
           "inputs": {
             "param_name": {"type": "int"|"rational"|"bool"|"str", "value": "..."}
           },
           "expected_outputs": {
             "return": {"type": "int"|"rational"|"bool"|"str", "value": "..."}
           }
         }
       ],
       "violated_invariant": "Description of the invariant that broke",
       "reason": null
     }
     ```
     For tuple returns of length k, output `"return_0"`, `"return_1"`, ..., `"return_{k-1}"` in `expected_outputs`.
     Serialize `z3.IntNumRef` as `{"type": "int", "value": str(val.as_long())}`.
     Serialize `z3.RatNumRef` as `{"type": "rational", "value": f"{val.numerator_as_long()}/{val.denominator_as_long()}"}`.
     Serialize `z3.BoolRef` as `{"type": "bool", "value": bool(z3.is_true(val))}`.
   - When `s.check() == z3.unknown`:
     `{"status": "UNKNOWN", "mode": mode, "calls": [], "violated_invariant": null, "reason": s.reason_unknown()}`

STRICT RULES FOR `python_check_expr`:
- Provide a single valid side-effect-free Python boolean expression that returns `True` when ALL invariants hold on the real Python function's inputs/results and `False` when an invariant is violated.
- Use ONLY `call_0_args` (dict), `call_0_result` (and `call_1_args`, `call_1_result` when `mode == "relational"`), plus built-ins `sum`, `abs`, `min`, `max`, `len`, `all`, `any`, `int`, `float`, `bool`, `str`, `Fraction`, `Decimal`.
- Do NOT use attribute access (like `.get()`) or comprehensions; use subscripting like `call_0_args['amount']` and `call_0_result[0]`.
- Express conditional invariants ("if P then Q") as `((not P) or Q)`, never simply `P`.
"""


def _extract_token_usage(response: Any) -> TokenUsage:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return TokenUsage()
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    completion_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    total_tokens = int(
        getattr(usage, "total_token_count", 0) or (prompt_tokens + completion_tokens)
    )
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
    )


def _format_spec_prompt(spec: FunctionSpec) -> str:
    params_desc = ", ".join(
        f"{p.name}: {p.annotation or 'Any'}" for p in spec.params
    ) or "(none)"
    pre_desc = "\n".join(f"- {item}" for item in spec.preconditions) or "- None specified"
    inv_desc = "\n".join(f"- {item}" for item in spec.invariants)
    return (
        f"Target Function Name: {spec.name}\n"
        f"Parameters: {params_desc}\n"
        f"Return Type: {spec.return_type or 'Any'}\n\n"
        f"Preconditions:\n{pre_desc}\n\n"
        f"Invariants to Verify:\n{inv_desc}\n\n"
        f"Python Function Source:\n```python\n{spec.source}\n```\n"
    )


class GeminiTranslator:
    """Translates Python functions and invariants to Z3 scripts using google-genai."""

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        client: Any | None = None,
    ) -> None:
        load_dotenv(override=False)
        self.model = model or os.environ.get("INVAR_MODEL") or DEFAULT_MODEL
        self._api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self._client = client

    @property
    def client(self) -> Any:
        """Lazily initialize the google-genai client after verifying GEMINI_API_KEY."""
        if self._client is None:
            if not self._api_key:
                raise RuntimeError(
                    "GEMINI_API_KEY is not set. Add GEMINI_API_KEY to your .env file "
                    "or export it in your environment."
                )
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(timeout=60_000),
            )
        return self._client

    def _generate(self, prompt: str) -> tuple[Z3Translation, TokenUsage]:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=Z3Translation,
            temperature=0.0,
        )
        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=config,
        )
        usage = _extract_token_usage(response)
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, Z3Translation):
            return parsed, usage
        if isinstance(parsed, dict):
            return Z3Translation.model_validate(parsed), usage
        text = getattr(response, "text", None)
        if not text:
            raise RuntimeError("Gemini returned an empty response without parsed JSON.")
        return Z3Translation.model_validate_json(text), usage

    def translate(self, spec: FunctionSpec) -> tuple[Z3Translation, TokenUsage]:
        """Generate an initial Z3 formalization and Python sanity check expression."""
        prompt = (
            "Formalize the following Python function and invariants into a complete Z3 "
            "verification script and matching `python_check_expr`.\n\n"
            + _format_spec_prompt(spec)
        )
        return self._generate(prompt)

    def repair(
        self,
        spec: FunctionSpec,
        previous_script: str,
        error_feedback: str,
        previous_check_expr: str | None = None,
    ) -> tuple[Z3Translation, TokenUsage]:
        """Repair a failing Z3 script or drift mismatch using exact error feedback."""
        prompt = (
            "The previous formalization failed or suffered translation drift. "
            "Fix the Z3 script and/or `python_check_expr` so that it accurately models "
            "the real Python function and follows every rule.\n\n"
            + _format_spec_prompt(spec)
            + f"\nPrevious `python_check_expr`: {previous_check_expr or 'N/A'}\n"
            + f"\nPrevious Z3 Script:\n```python\n{previous_script}\n```\n\n"
            + f"Error / Mismatch Feedback:\n{error_feedback}\n"
        )
        return self._generate(prompt)
