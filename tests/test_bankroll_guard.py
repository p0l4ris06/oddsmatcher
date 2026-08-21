from __future__ import annotations

import pytest

from core.bankroll_guard import BankrollPolicy, assess_opportunities, assess_opportunity


def test_rejects_when_overdraft_would_fund_back_stake():
    decision = assess_opportunity(
        {"stake": 20, "liability": 84.14, "profit": 15.86},
        available_cash=10,
        exchange_balance=100,
        policy=BankrollPolicy(),
    )
    assert decision.approved is False
    assert "back stake" in decision.reason


def test_rejects_when_exchange_balance_cannot_cover_liability_and_buffer():
    decision = assess_opportunity(
        {"stake": 20, "liability": 84.14, "profit": 15.86},
        available_cash=100,
        exchange_balance=90,
        policy=BankrollPolicy(exchange_buffer=10),
    )
    assert decision.approved is False
    assert "liability" in decision.reason


def test_caps_total_open_liability():
    decision = assess_opportunity(
        {"stake": 20, "liability": 84.14, "profit": 15.86},
        available_cash=100,
        exchange_balance=200,
        open_liability=30,
        policy=BankrollPolicy(max_open_liability=100),
    )
    assert decision.approved is False
    assert "open liability" in decision.reason


def test_approves_fully_funded_positive_opportunity():
    decision = assess_opportunity(
        {"stake": 20, "liability": 84.14, "profit": 15.86},
        available_cash=100,
        exchange_balance=200,
        open_liability=0,
        policy=BankrollPolicy(exchange_buffer=20, max_open_liability=150),
    )
    assert decision.approved is True
    assert decision.required_cash == pytest.approx(104.14)
    assert decision.projected_profit == pytest.approx(15.86)


@pytest.mark.parametrize("field", ["stake", "liability", "profit"])
def test_rejects_missing_or_invalid_financial_fields(field):
    opportunity = {"stake": 20, "liability": 84.14, "profit": 15.86}
    opportunity[field] = None
    decision = assess_opportunity(
        opportunity,
        available_cash=100,
        exchange_balance=200,
    )
    assert decision.approved is False


def test_portfolio_guard_reserves_cash_and_liability_across_approved_opportunities():
    opportunities = [
        {"stake": 20, "liability": 40, "profit": 8},
        {"stake": 20, "liability": 40, "profit": 8},
    ]

    decisions = assess_opportunities(
        opportunities,
        available_cash=30,
        exchange_balance=100,
        policy=BankrollPolicy(exchange_buffer=10, max_open_liability=100),
    )

    assert [decision.approved for decision in decisions] == [True, False]
    assert "back stake" in decisions[1].reason
