"""Deterministic overdraft repayment projections for review and budgeting."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

PENNY = Decimal("0.01")


@dataclass(frozen=True)
class Cashflow:
    month: int
    amount: Decimal
    status: str
    source: str = "other"

    def __post_init__(self) -> None:
        if self.month < 1:
            raise ValueError("cashflow month must be at least 1")
        if self.amount < 0:
            raise ValueError("cashflow amount cannot be negative")
        if self.status not in {"pending", "realised", "voided"}:
            raise ValueError("cashflow status must be pending, realised, or voided")


@dataclass(frozen=True)
class RepaymentMonth:
    month: int
    base_payment: Decimal
    extra_payment: Decimal
    pending_cashflow: Decimal
    closing_balance: Decimal


@dataclass(frozen=True)
class RepaymentProjection:
    months: tuple[RepaymentMonth, ...]
    payoff_month: int | None
    total_paid: Decimal


def _money(value: Decimal) -> Decimal:
    return value.quantize(PENNY, rounding=ROUND_HALF_UP)


def project_overdraft(
    *,
    opening_balance: Decimal,
    monthly_payment: Decimal,
    months: int,
    cashflows: list[Cashflow] | None = None,
    payment_overrides: dict[int, Decimal] | None = None,
) -> RepaymentProjection:
    """Project fixed payments, counting only realised extra cash."""
    balance = _money(opening_balance)
    payment_budget = _money(monthly_payment)
    if balance < 0 or payment_budget < 0:
        raise ValueError("balances and payments cannot be negative")
    if months < 0:
        raise ValueError("months cannot be negative")

    cashflows_by_month: dict[int, list[Cashflow]] = {}
    for cashflow in cashflows or []:
        cashflows_by_month.setdefault(cashflow.month, []).append(cashflow)
    overrides = {month: _money(amount) for month, amount in (payment_overrides or {}).items()}
    if any(month < 1 for month in overrides):
        raise ValueError("payment override month must be at least 1")
    if any(amount < 0 for amount in overrides.values()):
        raise ValueError("payment override cannot be negative")

    rows: list[RepaymentMonth] = []
    total_paid = Decimal("0.00")
    payoff_month: int | None = 0 if balance == 0 else None
    for month in range(1, months + 1):
        month_cashflows = cashflows_by_month.get(month, [])
        realised = _money(sum(
            (item.amount for item in month_cashflows if item.status == "realised"),
            Decimal("0"),
        ))
        pending = _money(sum(
            (item.amount for item in month_cashflows if item.status == "pending"),
            Decimal("0"),
        ))
        base_budget = overrides.get(month, payment_budget)
        base_payment = min(balance, base_budget)
        balance = _money(balance - base_payment)
        extra_payment = min(balance, realised)
        balance = _money(balance - extra_payment)
        total_paid = _money(total_paid + base_payment + extra_payment)
        rows.append(RepaymentMonth(month, base_payment, extra_payment, pending, balance))
        if balance == 0:
            payoff_month = month
            break

    return RepaymentProjection(tuple(rows), payoff_month, total_paid)
