from decimal import Decimal

import pytest

from core.repayment_plan import Cashflow, project_overdraft


def test_fixed_monthly_payment_clears_overdraft_without_counting_more_than_balance():
    projection = project_overdraft(
        opening_balance=Decimal("900"),
        monthly_payment=Decimal("100"),
        months=12,
    )

    assert projection.payoff_month == 9
    assert projection.total_paid == Decimal("900.00")
    assert projection.months[-1].closing_balance == Decimal("0.00")


def test_only_realised_cashflows_reduce_debt_and_pending_bets_stay_separate():
    projection = project_overdraft(
        opening_balance=Decimal("900"),
        monthly_payment=Decimal("100"),
        months=3,
        cashflows=[
            Cashflow(month=1, amount=Decimal("30"), status="realised", source="sale"),
            Cashflow(month=1, amount=Decimal("80"), status="pending", source="bet"),
            Cashflow(month=2, amount=Decimal("25"), status="voided", source="bet"),
            Cashflow(month=3, amount=Decimal("40"), status="realised", source="work"),
        ],
    )

    assert projection.months[0].extra_payment == Decimal("30.00")
    assert projection.months[0].pending_cashflow == Decimal("80.00")
    assert projection.months[1].extra_payment == Decimal("0.00")
    assert projection.months[-1].closing_balance == Decimal("530.00")
    assert projection.total_paid == Decimal("370.00")


def test_monthly_payment_overrides_model_missed_and_partial_base_payments():
    projection = project_overdraft(
        opening_balance=Decimal("300"),
        monthly_payment=Decimal("100"),
        months=3,
        payment_overrides={2: Decimal("0"), 3: Decimal("40")},
    )

    assert [row.base_payment for row in projection.months] == [
        Decimal("100.00"), Decimal("0.00"), Decimal("40.00")
    ]
    assert projection.payoff_month is None
    assert projection.months[-1].closing_balance == Decimal("160.00")


def test_rejects_negative_cashflow_and_unknown_status():
    with pytest.raises(ValueError, match="cashflow amount"):
        Cashflow(month=1, amount=Decimal("-1"), status="realised")
    with pytest.raises(ValueError, match="status"):
        Cashflow(month=1, amount=Decimal("1"), status="expected")
