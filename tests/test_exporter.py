"""Tests for pytest counterexample export and generated test execution."""

import subprocess
import sys
from pathlib import Path

from invar.exporter import export_pytest_file
from invar.models import (
    CounterexampleCall,
    TypedValue,
    VerificationResult,
    VerificationStatus,
)
from invar.parser import parse_file

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_exporter_writes_runnable_failing_pytest(tmp_path: Path) -> None:
    spec = parse_file(EXAMPLES_DIR / "rbac_policy.py")[0]
    res = VerificationResult(
        func_name="can_access_document",
        status=VerificationStatus.DISPROVED,
        backend="z3",
        mode="single",
        calls=[
            CounterexampleCall(
                inputs={
                    "user_tenant_id": TypedValue(type="int", value="1"),
                    "doc_tenant_id": TypedValue(type="int", value="2"),
                    "user_role": TypedValue(type="str", value="admin"),
                    "is_suspended": TypedValue(type="bool", value=False),
                    "is_guest_share": TypedValue(type="bool", value=False),
                    "action": TypedValue(type="str", value="read"),
                }
            )
        ],
        violated_invariant="Cross-tenant admin read leak",
        python_check_expr=(
            "not call_0_result if call_0_args['user_tenant_id'] != call_0_args['doc_tenant_id'] "
            "and not (call_0_args['is_guest_share'] and call_0_args['user_role'] == 'guest' "
            "and call_0_args['action'] == 'read' and not call_0_args['is_suspended']) else True"
        ),
    )

    out_file = tmp_path / "test_generated_counterexample.py"
    export_pytest_file([(spec, res)], out_file)
    content = out_file.read_text(encoding="utf-8")
    assert "def test_invar_can_access_document_counterexample_1" in content

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(out_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "Cross-tenant admin read leak" in proc.stdout
