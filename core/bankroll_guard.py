"""Risk guardrails separating matched-betting bankroll from debt repayment."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class BankrollPolicy:
    """Conservative funding limits evaluated before an opportunity is alerted."""

    exchange_buffer: float = 0.0
    max_open_liability: float | None = None
    require_positive_profit: bool = True

    def __post_init__(self) -> None:
        if self.exchange_buffer < 0:
            raise ValueError("exchange_buffer cannot be negative")
        if self.max_open_liability is not None and self.max_open_liability < 0:
            raise ValueError("max_open_liability cannot be negative")


@dataclass(frozen=True)
class BankrollDecision:
    approved: bool
    reason: str
    required_cash: float
    projected_profit: float


def assess_opportunities(
    opportunities: list[Mapping[str, Any]],
    *,
    available_cash: float,
    exchange_balance: float,
    open_liability: float = 0.0,
    policy: BankrollPolicy | None = None,
) -> list[BankrollDecision]:
    """Assess a sequence while reserving funds for each approved opportunity."""
    remaining_cash = available_cash
    remaining_exchange = exchange_balance
    current_exposure = open_liability
    decisions: list[BankrollDecision] = []

    for opportunity in opportunities:
        decision = assess_opportunity(
            opportunity,
            available_cash=remaining_cash,
            exchange_balance=remaining_exchange,
            open_liability=current_exposure,
            policy=policy,
        )
        decisions.append(decision)
        if decision.approved:
            stake = float(opportunity["stake"])
            liability = float(opportunity["liability"])
            remaining_cash -= stake
            remaining_exchange -= liability
            current_exposure += liability

    return decisions


def assess_opportunity(
    opportunity: Mapping[str, Any],
    *,
    available_cash: float,
    exchange_balance: float,
    open_liability: float = 0.0,
    policy: BankrollPolicy | None = None,
) -> BankrollDecision:
    """Reject opportunities that require debt or exceed funded exposure.

    ``available_cash`` must exclude overdraft/credit and essential spending.
    ``exchange_balance`` is cleared cash at the exchange. This function never
    treats expected winnings as available funding.
    """
    active = policy or BankrollPolicy()
    try:
        stake = float(opportunity["stake"])
        liability = float(opportunity["liability"])
        profit = float(opportunity["profit"])
        cash = float(available_cash)
        exchange_cash = float(exchange_balance)
        current_exposure = float(open_liability)
    except (KeyError, TypeError, ValueError):
        return BankrollDecision(False, "missing or invalid financial field", 0.0, 0.0)

    if min(stake, liability, cash, exchange_cash, current_exposure) < 0:
        return BankrollDecision(False, "financial values cannot be negative", 0.0, profit)
    required_cash = stake + liability
    if active.require_positive_profit and profit <= 0:
        return BankrollDecision(False, "projected profit must be positive", required_cash, profit)
    if cash < stake:
        return BankrollDecision(False, "available cash cannot cover back stake without debt", required_cash, profit)
    if exchange_cash < liability + active.exchange_buffer:
        return BankrollDecision(False, "exchange balance cannot cover liability and buffer", required_cash, profit)
    if active.max_open_liability is not None and current_exposure + liability > active.max_open_liability:
        return BankrollDecision(False, "maximum open liability would be exceeded", required_cash, profit)
    return BankrollDecision(True, "fully funded within bankroll limits", required_cash, profit)
