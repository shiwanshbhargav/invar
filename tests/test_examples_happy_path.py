"""Standard happy-path unit tests that PASS 100% on the three buggy examples."""

from examples.rbac_policy import can_access_document
from examples.saas_billing import calculate_saas_invoice
from examples.vault_ledger import settle_vault_transfer


def test_saas_billing_happy_paths() -> None:
    small = calculate_saas_invoice(
        seats=5,
        active_days=30,
        cycle_days=30,
        plan_discount_pct=10,
        promo_discount_pct=10,
        loyalty_credit_cents=500,
    )
    large = calculate_saas_invoice(
        seats=20,
        active_days=30,
        cycle_days=30,
        plan_discount_pct=10,
        promo_discount_pct=10,
        loyalty_credit_cents=500,
    )
    prorated = calculate_saas_invoice(
        seats=1,
        active_days=15,
        cycle_days=30,
        plan_discount_pct=20,
        promo_discount_pct=10,
        loyalty_credit_cents=200,
    )

    assert small == 7500
    assert large == 23500
    assert prorated == 500
    assert 0 <= small <= large


def test_rbac_policy_happy_paths() -> None:
    assert can_access_document(1, 1, "admin", False, False, "write") is True
    assert can_access_document(1, 1, "member", False, False, "write") is True
    assert can_access_document(1, 1, "guest", False, False, "read") is True
    assert can_access_document(1, 1, "guest", False, False, "write") is False
    assert can_access_document(1, 1, "admin", True, False, "read") is False
    assert can_access_document(1, 2, "member", False, False, "read") is False
    assert can_access_document(1, 2, "guest", False, True, "read") is True
    assert can_access_document(1, 2, "guest", False, True, "write") is False


def test_vault_ledger_happy_paths() -> None:
    u1, c1, t1 = settle_vault_transfer(100_000, 50_000, 10_000, 10_000, 100, 50)
    assert (u1, c1, t1) == (89_900, 60_050, 10_050)
    assert u1 + c1 + t1 == 160_000
    assert min(u1, c1, t1) >= 0

    u2, c2, t2 = settle_vault_transfer(50_000, 0, 0, 20_000, 200, 25)
    assert (u2, c2, t2) == (29_600, 20_100, 300)
    assert u2 + c2 + t2 == 50_000
    assert min(u2, c2, t2) >= 0
