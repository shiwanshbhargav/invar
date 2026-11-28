"""Tests for the AST-gated Z3 SandboxRunner."""

import os

from invar.runner import SandboxRunner, validate_z3_script


def test_ast_gate_rejects_disallowed_imports_and_floats() -> None:
    assert "Disallowed import 'os'" in (validate_z3_script("import os\nprint(os.getcwd())") or "")
    assert "Disallowed import from 'subprocess'" in (
        validate_z3_script("from subprocess import run") or ""
    )
    assert "Disallowed builtin call 'eval()'" in (
        validate_z3_script("import z3\neval('1+1')") or ""
    )
    assert "Disallowed dunder attribute" in (
        validate_z3_script("import z3\nx = ().__class__") or ""
    )
    assert "floating-point Z3" in (
        validate_z3_script("import z3\nx = z3.FP('x', z3.Float64())") or ""
    )


def test_runner_executes_real_z3_unsat_and_scrubs_env(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-key-should-never-leak")
    script = """import json
import z3

x = z3.Int("x")
s = z3.Solver()
s.add(x >= 0)
s.add(z3.Not(x + 1 >= 1))
if s.check() == z3.unsat:
    print(json.dumps({"status": "PROVED", "mode": "single", "calls": [], "violated_invariant": None, "reason": None}))
"""
    runner = SandboxRunner()
    res = runner.run(script, timeout=10.0)
    assert res.exit_code == 0
    assert res.timed_out is False
    assert res.parsed_output is not None
    assert res.parsed_output["status"] == "PROVED"

    from invar.runner import _build_scrubbed_env

    scrubbed = _build_scrubbed_env()
    assert "GEMINI_API_KEY" not in scrubbed


def test_runner_enforces_timeout() -> None:
    infinite_loop_script = """import json
import z3

while True:
    pass
"""
    runner = SandboxRunner()
    res = runner.run(infinite_loop_script, timeout=0.5)
    assert res.timed_out is True
    assert res.exit_code == -1
    assert "timed out" in res.stderr.lower()
