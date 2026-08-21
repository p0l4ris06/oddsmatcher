import pytest

from core.math_engine import (
    check_liquidity,
    free_bet_snr_lay_stake,
    free_bet_snr_rating_percentage,
    lay_liability,
    qualifying_lay_stake,
    qualifying_rating_percentage,
)


def test_qualifying_lay_stake_matches_spec_formula():
    # Back £50 at 3.0 with a bookmaker, lay at 3.1 on the exchange, 5% commission.
    result = qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=3.1, commission=0.05)
    expected = (50 * 3.0) / (3.1 - 0.05)
    assert result == pytest.approx(expected)


def test_qualifying_rating_percentage_matches_equalized_return_with_commission():
    result = qualifying_rating_percentage(back_odds=3.0, lay_odds=3.1, commission=0.05)
    expected_lay_stake = (50 * 3.0) / (3.1 - 0.05)
    equalized_return = 50 * 3.0 - expected_lay_stake * (3.1 - 1)
    assert result == pytest.approx((equalized_return / 50) * 100)


def test_free_bet_snr_lay_stake_matches_spec_formula():
    result = free_bet_snr_lay_stake(free_bet_stake=20, back_odds=4.0, lay_odds=4.2, commission=0.02)
    expected = (20 * (4.0 - 1)) / (4.2 - 0.02)
    assert result == pytest.approx(expected)


def test_free_bet_snr_rating_percentage_matches_guaranteed_profit_formula():
    result = free_bet_snr_rating_percentage(back_odds=4.0, lay_odds=4.2, commission=0.02)
    expected_lay_stake = (20 * (4.0 - 1)) / (4.2 - 0.02)
    expected_profit = expected_lay_stake * (1 - 0.02)
    assert result == pytest.approx(expected_profit / 20 * 100)


def test_lay_liability():
    # Owe stake * (odds - 1) if the lay loses.
    assert lay_liability(lay_stake=10, lay_odds=3.0) == pytest.approx(20)


def test_check_liquidity_flags_insufficient_depth():
    assert check_liquidity(required_lay_stake=100, available_liquidity=150) is True
    assert check_liquidity(required_lay_stake=100, available_liquidity=50) is False
    assert check_liquidity(required_lay_stake=100, available_liquidity=None) is False


def test_invalid_odds_raise():
    with pytest.raises(ValueError):
        qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=0.05, commission=0.05)
