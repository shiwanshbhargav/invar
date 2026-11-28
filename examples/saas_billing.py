"""Global SaaS subscription billing example with proration, tier cliff, and coupon bugs."""

from __future__ import annotations


def calculate_saas_invoice(
    seats: int,
    active_days: int,
    cycle_days: int,
    plan_discount_pct: int,
    promo_discount_pct: int,
    loyalty_credit_cents: int,
) -> int:
    """Compute a prorated SaaS subscription invoice in integer cents.

    Preconditions:
        - seats >= 1 and seats <= 10000
        - cycle_days >= 1 and cycle_days <= 366
        - active_days >= 1 and active_days <= cycle_days
        - plan_discount_pct >= 0 and plan_discount_pct <= 50
        - promo_discount_pct >= 0 and promo_discount_pct <= 60
        - loyalty_credit_cents >= 0 and loyalty_credit_cents <= 100000

    Invariants:
        - Invoice total in cents must never be negative (result >= 0).
        - Upgrading seats with identical cycle, discounts, and loyalty credit must never lower the invoice (monotonically non-decreasing in seats).
    """
    if seats < 1 or cycle_days < 1 or active_days < 1 or active_days > cycle_days:
        raise ValueError("Invalid seat count or billing cycle window.")

    unit_price_cents = 2000 if seats <= 10 else 1500
    gross_cents = (seats * unit_price_cents * active_days) // cycle_days

    combined_discount_pct = plan_discount_pct + promo_discount_pct
    discounted_cents = (gross_cents * (100 - combined_discount_pct)) // 100
    return discounted_cents - loyalty_credit_cents
