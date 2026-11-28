"""Sandboxed subprocess runner with AST security checks for generated Z3 scripts."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from invar.models import RunnerResult

ALLOWED_IMPORTS = frozenset({"z3", "json", "fractions"})
FORBIDDEN_CALLS = frozenset(
    {
        "exec",
        "eval",
        "compile",
        "__import__",
        "open",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
        "input",
        "dir",
    }
)
FORBIDDEN_Z3_FP_SYMBOLS = frozenset(
    {
        "FP",
        "FPSort",
        "fpAdd",
        "fpSub",
        "fpMul",
        "fpDiv",
        "fpLT",
        "fpGT",
        "fpLEQ",
        "fpGEQ",
        "fpEQ",
        "fpNEQ",
        "fpAbs",
        "fpNeg",
        "fpToReal",
        "RealToFP",
        "Float16",
        "Float32",
        "Float64",
        "Float128",
    }
)


def validate_z3_script(script: str) -> str | None:
    """Validate that a generated Z3 script uses only allowed imports and exact arithmetic.

    Returns an error description if validation fails, or None when the script is safe.
    """
    try:
        tree = ast.parse(script)
    except SyntaxError as exc:
        return f"SyntaxError in generated Z3 script at line {exc.lineno}: {exc.msg}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORTS:
                    return (
                        f"Disallowed import '{alias.name}'. "
                        f"Allowed imports are: {', '.join(sorted(ALLOWED_IMPORTS))}."
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or not node.module:
                return "Disallowed relative import in generated Z3 script."
            root = node.module.split(".", 1)[0]
            if root not in ALLOWED_IMPORTS:
                return (
                    f"Disallowed import from '{node.module}'. "
                    f"Allowed imports are: {', '.join(sorted(ALLOWED_IMPORTS))}."
                )
            for alias in node.names:
                if alias.name in FORBIDDEN_Z3_FP_SYMBOLS:
                    return (
                        f"Disallowed floating-point Z3 symbol '{alias.name}'. "
                        "Use exact z3.Real / z3.Int arithmetic instead."
                    )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                return f"Disallowed builtin call '{node.func.id}()' in sandboxed Z3 script."
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                return f"Disallowed dunder attribute access '.{node.attr}'."
            if node.attr in FORBIDDEN_Z3_FP_SYMBOLS:
                return (
                    f"Disallowed floating-point Z3 attribute '.{node.attr}'. "
                    "Use exact z3.Real / z3.Int arithmetic instead."
                )
        elif isinstance(node, ast.Name):
            if node.id == "__builtins__":
                return "Disallowed reference to '__builtins__'."
            if node.id in FORBIDDEN_Z3_FP_SYMBOLS:
                return (
                    f"Disallowed floating-point Z3 symbol '{node.id}'. "
                    "Use exact z3.Real / z3.Int arithmetic instead."
                )

    return None


def _build_scrubbed_env() -> dict[str, str]:
    """Build a minimal subprocess environment that strips API keys and user secrets."""
    kept_keys = ("PATH", "LANG", "LC_ALL", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH", "SYSTEMROOT")
    env = {key: os.environ[key] for key in kept_keys if key in os.environ}
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _parse_last_json_line(stdout: str) -> dict[str, Any] | None:
    """Extract the last JSON object printed on stdout."""
    for raw_line in reversed(stdout.splitlines()):
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


class SandboxRunner:
    """Executes Z3 Python scripts inside a restricted, timed subprocess."""

    def run(self, script: str, *, timeout: float = 15.0) -> RunnerResult:
        """Validate AST restrictions and run the Z3 script in an isolated directory."""
        security_error = validate_z3_script(script)
        if security_error is not None:
            return RunnerResult(
                exit_code=1,
                stdout="",
                stderr=security_error,
                timed_out=False,
                duration_ms=0.0,
                parsed_output=None,
                security_error=security_error,
            )

        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="invar_z3_") as tmpdir:
            script_path = Path(tmpdir) / "verify_z3.py"
            script_path.write_text(script, encoding="utf-8")

            try:
                completed = subprocess.run(
                    [sys.executable, str(script_path)],
                    cwd=tmpdir,
                    env=_build_scrubbed_env(),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired as exc:
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
                timeout_msg = f"Z3 verification subprocess timed out after {timeout}s."
                combined_err = f"{stderr.strip()}\n{timeout_msg}".strip()
                return RunnerResult(
                    exit_code=-1,
                    stdout=stdout,
                    stderr=combined_err,
                    timed_out=True,
                    duration_ms=elapsed_ms,
                    parsed_output=None,
                )

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        parsed_output = _parse_last_json_line(completed.stdout)
        return RunnerResult(
            exit_code=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            timed_out=False,
            duration_ms=elapsed_ms,
            parsed_output=parsed_output,
        )
