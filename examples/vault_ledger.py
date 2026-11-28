"""Global FinTech / DeFi multi-party vault ledger settlement example."""

from __future__ import annotations


def settle_vault_transfer(
    user_vault_balance: int,
    counterparty_balance: int,
    treasury_balance: int,
    withdraw_amount: int,
    fee_bps: int,
    partner_rebate_pct: int,
) -> tuple[int, int, int]:
    """Settle a multi-party vault withdrawal with protocol fee and partner rebate.

    Preconditions:
        - user_vault_balance >= 0 and counterparty_balance >= 0 and treasury_balance >= 0
        - withdraw_amount >= 1 and withdraw_amount <= user_vault_balance
        - fee_bps >= 0 and fee_bps <= 1000
        - partner_rebate_pct >= 0 and partner_rebate_pct <= 100

    Invariants:
        - All resulting balances (new_user, new_counterparty, new_treasury) must be non-negative (>= 0).
        - Total balances must be strictly conserved: sum of returned balances equals user_vault_balance + counterparty_balance + treasury_balance.
    """
    if withdraw_amount <= 0 or withdraw_amount > user_vault_balance:
        raise ValueError("Invalid withdrawal amount.")

    total_fee = (withdraw_amount * fee_bps) // 10_000
    partner_rebate = (total_fee * partner_rebate_pct + 50) // 100
    treasury_fee = (total_fee * (100 - partner_rebate_pct) + 50) // 100

    new_user = user_vault_balance - withdraw_amount - total_fee
    new_counterparty = counterparty_balance + withdraw_amount + partner_rebate
    new_treasury = treasury_balance + treasury_fee
    return new_user, new_counterparty, new_treasury
