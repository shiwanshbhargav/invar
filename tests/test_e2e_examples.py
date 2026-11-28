"""End-to-end verification tests running real Z3 + CLI against all 3 global examples."""

import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from invar import cli
from invar.models import TokenUsage, Z3Translation

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"
runner = CliRunner()

_SAAS_Z3_SCRIPT = """import json
import z3

def z3_invoice(seats, active_days, cycle_days, plan_pct, promo_pct, credit):
    unit_price = z3.If(seats <= 10, 2000, 1500)
    gross = (seats * unit_price * active_days) / cycle_days
    combined = plan_pct + promo_pct
    discounted = (gross * (100 - combined)) / 100
    return discounted - credit

seats_0 = z3.Int("seats_0")
seats_1 = z3.Int("seats_1")
active_days = z3.Int("active_days")
cycle_days = z3.Int("cycle_days")
plan_pct = z3.Int("plan_pct")
promo_pct = z3.Int("promo_pct")
credit = z3.Int("credit")

res_0 = z3_invoice(seats_0, active_days, cycle_days, plan_pct, promo_pct, credit)
res_1 = z3_invoice(seats_1, active_days, cycle_days, plan_pct, promo_pct, credit)

s = z3.Solver()
s.add(seats_0 >= 1, seats_0 <= 10000, seats_1 >= 1, seats_1 <= 10000, seats_0 < seats_1)
s.add(cycle_days >= 1, cycle_days <= 366, active_days >= 1, active_days <= cycle_days)
s.add(plan_pct >= 0, plan_pct <= 50, promo_pct >= 0, promo_pct <= 60)
s.add(credit >= 0, credit <= 100000)

s.add(z3.Not(z3.And(res_0 >= 0, res_1 >= 0, res_0 <= res_1)))

if s.check() == z3.unsat:
    print(json.dumps({"status": "PROVED", "mode": "relational", "calls": [], "violated_invariant": None, "reason": None}))
elif s.check() == z3.sat:
    m = s.model()
    def iv(expr):
        return str(m.eval(expr, model_completion=True).as_long())
    common = {
        "active_days": {"type": "int", "value": iv(active_days)},
        "cycle_days": {"type": "int", "value": iv(cycle_days)},
        "plan_discount_pct": {"type": "int", "value": iv(plan_pct)},
        "promo_discount_pct": {"type": "int", "value": iv(promo_pct)},
        "loyalty_credit_cents": {"type": "int", "value": iv(credit)},
    }
    print(json.dumps({
        "status": "DISPROVED",
        "mode": "relational",
        "calls": [
            {"inputs": {"seats": {"type": "int", "value": iv(seats_0)}, **common}, "expected_outputs": {"return": {"type": "int", "value": iv(res_0)}}},
            {"inputs": {"seats": {"type": "int", "value": iv(seats_1)}, **common}, "expected_outputs": {"return": {"type": "int", "value": iv(res_1)}}},
        ],
        "violated_invariant": "Invoice must be non-negative and monotonically non-decreasing in seats",
        "reason": None,
    }))
"""

_RBAC_Z3_SCRIPT = """import json
import z3

ROLES = {0: "admin", 1: "member", 2: "guest"}
ACTIONS = {0: "read", 1: "write"}

user_tid = z3.Int("user_tenant_id")
doc_tid = z3.Int("doc_tenant_id")
role = z3.Int("user_role")
suspended = z3.Bool("is_suspended")
guest_share = z3.Bool("is_guest_share")
action = z3.Int("action")

res = z3.If(
    suspended,
    False,
    z3.If(
        user_tid == doc_tid,
        z3.If(z3.Or(role == 0, role == 1), True, action == 0),
        z3.If(
            z3.And(guest_share, role == 2, action == 0),
            True,
            z3.If(z3.Or(guest_share, role == 0), action == 0, False),
        ),
    ),
)

inv_suspended = z3.Implies(suspended, z3.Not(res))
inv_cross_tenant = z3.Implies(
    user_tid != doc_tid,
    res == z3.And(guest_share, role == 2, action == 0, z3.Not(suspended)),
)

s = z3.Solver()
s.add(user_tid >= 1, doc_tid >= 1)
s.add(z3.Or(role == 0, role == 1, role == 2))
s.add(z3.Or(action == 0, action == 1))
s.add(z3.Not(z3.And(inv_suspended, inv_cross_tenant)))

if s.check() == z3.unsat:
    print(json.dumps({"status": "PROVED", "mode": "single", "calls": [], "violated_invariant": None, "reason": None}))
elif s.check() == z3.sat:
    m = s.model()
    print(json.dumps({
        "status": "DISPROVED",
        "mode": "single",
        "calls": [{
            "inputs": {
                "user_tenant_id": {"type": "int", "value": str(m.eval(user_tid, model_completion=True).as_long())},
                "doc_tenant_id": {"type": "int", "value": str(m.eval(doc_tid, model_completion=True).as_long())},
                "user_role": {"type": "str", "value": ROLES[m.eval(role, model_completion=True).as_long()]},
                "is_suspended": {"type": "bool", "value": bool(z3.is_true(m.eval(suspended, model_completion=True)))},
                "is_guest_share": {"type": "bool", "value": bool(z3.is_true(m.eval(guest_share, model_completion=True)))},
                "action": {"type": "str", "value": ACTIONS[m.eval(action, model_completion=True).as_long()]},
            },
            "expected_outputs": {
                "return": {"type": "bool", "value": bool(z3.is_true(m.eval(res, model_completion=True)))}
            },
        }],
        "violated_invariant": "Cross-tenant access denied unless guest-shared read by non-suspended guest",
        "reason": None,
    }))
"""

_VAULT_Z3_SCRIPT = """import json
import z3

u = z3.Int("user_vault_balance")
c = z3.Int("counterparty_balance")
t = z3.Int("treasury_balance")
w = z3.Int("withdraw_amount")
bps = z3.Int("fee_bps")
pct = z3.Int("partner_rebate_pct")

total_fee = (w * bps) / 10000
rebate = (total_fee * pct + 50) / 100
treasury_fee = (total_fee * (100 - pct) + 50) / 100

new_u = u - w - total_fee
new_c = c + w + rebate
new_t = t + treasury_fee

s = z3.Solver()
s.add(u >= 0, c >= 0, t >= 0, w >= 1, w <= u, bps >= 0, bps <= 1000, pct >= 0, pct <= 100)
s.add(z3.Not(z3.And(new_u >= 0, new_c >= 0, new_t >= 0, new_u + new_c + new_t == u + c + t)))

if s.check() == z3.unsat:
    print(json.dumps({"status": "PROVED", "mode": "single", "calls": [], "violated_invariant": None, "reason": None}))
elif s.check() == z3.sat:
    m = s.model()
    def iv(expr):
        return str(m.eval(expr, model_completion=True).as_long())
    print(json.dumps({
        "status": "DISPROVED",
        "mode": "single",
        "calls": [{
            "inputs": {
                "user_vault_balance": {"type": "int", "value": iv(u)},
                "counterparty_balance": {"type": "int", "value": iv(c)},
                "treasury_balance": {"type": "int", "value": iv(t)},
                "withdraw_amount": {"type": "int", "value": iv(w)},
                "fee_bps": {"type": "int", "value": iv(bps)},
                "partner_rebate_pct": {"type": "int", "value": iv(pct)},
            },
            "expected_outputs": {
                "return_0": {"type": "int", "value": iv(new_u)},
                "return_1": {"type": "int", "value": iv(new_c)},
                "return_2": {"type": "int", "value": iv(new_t)},
            },
        }],
        "violated_invariant": "Resulting balances non-negative and total funds conserved",
        "reason": None,
    }))
"""

_TRANSLATIONS_BY_FUNC = {
    "calculate_saas_invoice": Z3Translation(
        mode="relational",
        explanation="Exact integer Z3 encoding of prorated tiered SaaS billing.",
        z3_script=_SAAS_Z3_SCRIPT,
        python_check_expr="call_0_result >= 0 and call_1_result >= 0 and call_0_result <= call_1_result",
    ),
    "can_access_document": Z3Translation(
        mode="single",
        explanation="Exact Z3 boolean and enum encoding of multi-tenant RBAC.",
        z3_script=_RBAC_Z3_SCRIPT,
        python_check_expr=(
            "(not call_0_result if call_0_args['is_suspended'] else True) and "
            "((call_0_result == (call_0_args['is_guest_share'] and call_0_args['user_role'] == 'guest' "
            "and call_0_args['action'] == 'read' and not call_0_args['is_suspended'])) "
            "if call_0_args['user_tenant_id'] != call_0_args['doc_tenant_id'] else True)"
        ),
    ),
    "settle_vault_transfer": Z3Translation(
        mode="single",
        explanation="Exact integer Z3 encoding of multi-party vault fee split.",
        z3_script=_VAULT_Z3_SCRIPT,
        python_check_expr=(
            "call_0_result[0] >= 0 and call_0_result[1] >= 0 and call_0_result[2] >= 0 and "
            "sum(call_0_result) == (call_0_args['user_vault_balance'] + "
            "call_0_args['counterparty_balance'] + call_0_args['treasury_balance'])"
        ),
    ),
}


class _FakeGeminiTranslator:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def translate(self, spec):
        return _TRANSLATIONS_BY_FUNC[spec.name], TokenUsage(
            prompt_tokens=100, completion_tokens=50, total_tokens=150
        )

    def repair(self, spec, previous_script, error_feedback, previous_check_expr=None):
        raise AssertionError(f"Unexpected repair needed for {spec.name}: {error_feedback}")


def test_cli_catches_all_three_global_examples_and_exports_failing_pytest(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("invar.translator.GeminiTranslator", _FakeGeminiTranslator)

    for idx, filename in enumerate(("saas_billing.py", "rbac_policy.py", "vault_ledger.py")):
        export_file = tmp_path / f"test_counterexample_{idx}.py"
        result = runner.invoke(
            cli.app,
            [
                "check",
                str(EXAMPLES_DIR / filename),
                "--show-proof",
                "--export-pytest",
                "--export-path",
                str(export_file),
            ],
        )
        assert result.exit_code == 1, result.output
        assert "DISPROVED" in result.output
        assert "CONFIRMED on real Python function" in result.output
        assert export_file.exists()

        pytest_proc = subprocess.run(
            [sys.executable, "-m", "pytest", str(export_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert pytest_proc.returncode == 1, pytest_proc.stdout


def test_cli_exits_zero_when_function_is_proved(monkeypatch, tmp_path: Path) -> None:
    safe_file = tmp_path / "safe_math.py"
    safe_file.write_text(
        '''def clamped_positive(x: int) -> int:
    """Clamp integer at zero.

    Invariants:
        - result >= 0
    """
    return x if x >= 0 else 0
''',
        encoding="utf-8",
    )

    class _ProvedTranslator:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def translate(self, spec):
            return (
                Z3Translation(
                    mode="single",
                    explanation="Exact clamp proof",
                    z3_script="""import json
import z3

x = z3.Int("x")
res = z3.If(x >= 0, x, 0)
s = z3.Solver()
s.add(z3.Not(res >= 0))
if s.check() == z3.unsat:
    print(json.dumps({"status": "PROVED", "mode": "single", "calls": [], "violated_invariant": None, "reason": None}))
""",
                    python_check_expr="call_0_result >= 0",
                ),
                TokenUsage(prompt_tokens=40, completion_tokens=20, total_tokens=60),
            )

    monkeypatch.setattr("invar.translator.GeminiTranslator", _ProvedTranslator)
    res = runner.invoke(cli.app, ["check", str(safe_file)])
    assert res.exit_code == 0, res.output
    assert "PROVED" in res.output
