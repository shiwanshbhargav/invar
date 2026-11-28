"""Tests for the AST and YAML specification parser."""

from pathlib import Path

import pytest

from invar.parser import parse_file, parse_source

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_parse_all_bundled_examples() -> None:
    saas_specs = parse_file(EXAMPLES_DIR / "saas_billing.py")
    assert len(saas_specs) == 1
    assert saas_specs[0].name == "calculate_saas_invoice"
    assert [p.name for p in saas_specs[0].params] == [
        "seats",
        "active_days",
        "cycle_days",
        "plan_discount_pct",
        "promo_discount_pct",
        "loyalty_credit_cents",
    ]
    assert saas_specs[0].return_type == "int"
    assert len(saas_specs[0].preconditions) == 6
    assert len(saas_specs[0].invariants) == 2

    rbac_specs = parse_file(EXAMPLES_DIR / "rbac_policy.py", func_name="can_access_document")
    assert len(rbac_specs) == 1
    assert rbac_specs[0].return_type == "bool"
    assert len(rbac_specs[0].invariants) == 2

    vault_specs = parse_file(EXAMPLES_DIR / "vault_ledger.py")
    assert len(vault_specs) == 1
    assert vault_specs[0].return_type == "tuple[int, int, int]"


def test_parse_yaml_spec_override(tmp_path: Path) -> None:
    src_file = tmp_path / "sample.py"
    src_file.write_text(
        '''def compute_discount(price: int, pct: int) -> int:
    """Compute discounted amount."""
    return price - (price * pct) // 100
''',
        encoding="utf-8",
    )
    spec_file = tmp_path / "spec.yaml"
    spec_file.write_text(
        """functions:
  compute_discount:
    preconditions:
      - price >= 0
      - 0 <= pct <= 100
    invariants:
      - result >= 0
      - result <= price
""",
        encoding="utf-8",
    )

    specs = parse_file(src_file, spec_path=spec_file)
    assert len(specs) == 1
    assert specs[0].name == "compute_discount"
    assert specs[0].preconditions == ["price >= 0", "0 <= pct <= 100"]
    assert specs[0].invariants == ["result >= 0", "result <= price"]


def test_parse_errors_for_missing_func_or_invariants() -> None:
    src = """def add(a: int, b: int) -> int:
    return a + b
"""
    with pytest.raises(ValueError, match="not found"):
        parse_source(src, func_name="missing_fn")

    with pytest.raises(ValueError, match="no invariants defined"):
        parse_source(src, func_name="add")

    with pytest.raises(ValueError, match="No functions"):
        parse_source(src)
