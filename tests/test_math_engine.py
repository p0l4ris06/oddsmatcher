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


# ===== Edge Cases =====

# Extreme odds values
def test_qualifying_with_very_high_odds():
    # Back at 100.0, lay at 101.0, commission 5%
    result = qualifying_lay_stake(back_stake=10, back_odds=100.0, lay_odds=101.0, commission=0.05)
    expected = (10 * 100.0) / (101.0 - 0.05)
    assert result == pytest.approx(expected)

    rating = qualifying_rating_percentage(back_odds=100.0, lay_odds=101.0, commission=0.05)
    # With high odds, rating approaches (1 - commission) * 100 = 95%
    # (100.0 * 0.95) / 100.95 * 100 = 94.1%
    assert rating == pytest.approx(94.1, abs=0.1)


def test_qualifying_with_very_low_odds():
    # Back at 1.01, lay at 1.02, commission 5%
    result = qualifying_lay_stake(back_stake=100, back_odds=1.01, lay_odds=1.02, commission=0.05)
    # lay_odds - commission = 1.02 - 0.05 = 0.97
    expected = (100 * 1.01) / 0.97
    assert result == pytest.approx(expected)

    rating = qualifying_rating_percentage(back_odds=1.01, lay_odds=1.02, commission=0.05)
    # Very low odds means poor rating
    assert rating < 100


def test_free_bet_snr_with_very_high_odds():
    result = free_bet_snr_lay_stake(free_bet_stake=10, back_odds=100.0, lay_odds=101.0, commission=0.05)
    expected = (10 * (100.0 - 1)) / (101.0 - 0.05)
    assert result == pytest.approx(expected)

    rating = free_bet_snr_rating_percentage(back_odds=100.0, lay_odds=101.0, commission=0.05)
    # Should be near 100% retention at high odds
    assert rating > 90


def test_free_bet_snr_with_low_odds():
    # Back odds must be > 1 for SNR, test with 1.5
    result = free_bet_snr_lay_stake(free_bet_stake=10, back_odds=1.5, lay_odds=1.6, commission=0.05)
    expected = (10 * (1.5 - 1)) / (1.6 - 0.05)
    assert result == pytest.approx(expected)

    rating = free_bet_snr_rating_percentage(back_odds=1.5, lay_odds=1.6, commission=0.05)
    assert rating > 0


# Boundary conditions - commission near 1
def test_qualifying_with_high_commission():
    # Commission at 20%
    result = qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=3.5, commission=0.20)
    expected = (50 * 3.0) / (3.5 - 0.20)
    assert result == pytest.approx(expected)

    rating = qualifying_rating_percentage(back_odds=3.0, lay_odds=3.5, commission=0.20)
    assert rating > 0


def test_qualifying_commission_equals_lay_odds_raises():
    # lay_odds - commission must be > 0
    with pytest.raises(ValueError, match="must be positive"):
        qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=0.05, commission=0.05)
    with pytest.raises(ValueError, match="must be positive"):
        qualifying_rating_percentage(back_odds=3.0, lay_odds=0.05, commission=0.05)
    with pytest.raises(ValueError, match="must be positive"):
        free_bet_snr_lay_stake(free_bet_stake=20, back_odds=4.0, lay_odds=0.05, commission=0.05)
    with pytest.raises(ValueError, match="must be positive"):
        free_bet_snr_rating_percentage(back_odds=4.0, lay_odds=0.05, commission=0.05)


# Zero and negative liquidity
def test_check_liquidity_zero():
    assert check_liquidity(required_lay_stake=100, available_liquidity=0) is False


def test_check_liquidity_negative():
    assert check_liquidity(required_lay_stake=100, available_liquidity=-10) is False


def test_check_liquidity_exact_match():
    # Exactly equal should pass
    assert check_liquidity(required_lay_stake=100, available_liquidity=100) is True


# Rounding behavior - check precision
def test_lay_stake_precision():
    # Test that results have reasonable precision
    result = qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=3.1, commission=0.05)
    # 150 / 3.05 = 49.180327...
    assert result == pytest.approx(49.1803, abs=1e-4)


def test_rating_percentage_precision():
    result = qualifying_rating_percentage(back_odds=3.0, lay_odds=3.1, commission=0.05)
    # (3.0 * 0.95) / 3.05 * 100 = 93.4426...
    assert result == pytest.approx(93.44, abs=0.01)


def test_free_bet_snr_rating_precision():
    result = free_bet_snr_rating_percentage(back_odds=4.0, lay_odds=4.2, commission=0.02)
    # ((4.0 - 1) / (4.2 - 0.02)) * (1 - 0.02) * 100
    # = (3 / 4.18) * 0.98 * 100 = 70.3349...
    assert result == pytest.approx(70.33, abs=0.01)


# Lay liability edge cases
def test_lay_liability_zero_odds():
    # lay_odds = 1 means no liability
    assert lay_liability(lay_stake=100, lay_odds=1.0) == 0.0


def test_lay_liability_high_odds():
    # High odds = high liability
    assert lay_liability(lay_stake=10, lay_odds=50.0) == 490.0


# Zero stake edge cases
def test_qualifying_zero_stake():
    result = qualifying_lay_stake(back_stake=0, back_odds=3.0, lay_odds=3.1, commission=0.05)
    assert result == 0.0

    rating = qualifying_rating_percentage(back_odds=3.0, lay_odds=3.1, commission=0.05)
    # Rating is independent of stake
    assert rating > 0


def test_free_bet_snr_zero_stake():
    result = free_bet_snr_lay_stake(free_bet_stake=0, back_odds=4.0, lay_odds=4.2, commission=0.02)
    assert result == 0.0


# Negative stake should work mathematically but may not be practical
def test_negative_stake():
    result = qualifying_lay_stake(back_stake=-50, back_odds=3.0, lay_odds=3.1, commission=0.05)
    assert result < 0


# Back odds of exactly 1 for SNR (edge case - stake not returned means no profit)
def test_free_bet_snr_back_odds_one():
    # back_odds = 1 means back_odds - 1 = 0, which is valid math (zero profit)
    result = free_bet_snr_lay_stake(free_bet_stake=10, back_odds=1.0, lay_odds=2.0, commission=0.05)
    assert result == 0.0


def test_free_bet_snr_back_odds_one_rating():
    # Rating should be 0% when back_odds = 1 (no profit possible)
    rating = free_bet_snr_rating_percentage(back_odds=1.0, lay_odds=2.0, commission=0.05)
    assert rating == 0.0


# Commission edge cases
def test_zero_commission():
    result = qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=3.1, commission=0.0)
    expected = (50 * 3.0) / 3.1
    assert result == pytest.approx(expected)

    rating = qualifying_rating_percentage(back_odds=3.0, lay_odds=3.1, commission=0.0)
    expected = (3.0 / 3.1) * 100
    assert rating == pytest.approx(expected)


def test_commission_near_lay_odds():
    # Commission just below lay_odds
    result = qualifying_lay_stake(back_stake=50, back_odds=3.0, lay_odds=1.1, commission=1.05)
    expected = (50 * 3.0) / (1.1 - 1.05)
    assert result == pytest.approx(expected)