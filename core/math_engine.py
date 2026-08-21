"""
Matched betting math engine.

Two calculation modes, matching the standard formulas used across matched
betting calculators (Oddsmonkey, Profit Accumulator, and equivalents):

Standard Qualifying Bet (own money, stake returned if you win the back bet):
    Lay_Stake  = (Back_Stake * Back_Odds) / (Lay_Odds - Commission)
    Rating %   = (Back_Odds * (1 - Commission) / (Lay_Odds - Commission)) * 100

Free Bet, Stake Not Returned (SNR):
    Lay_Stake  = (Free_Bet_Stake * (Back_Odds - 1)) / (Lay_Odds - Commission)
    Profit     = Lay_Stake * (1 - Commission)
    Rating %   = (Profit / Free_Bet_Stake) * 100

Commission is a decimal fraction of the exchange's cut on net winnings
(e.g. 5% -> 0.05), applied against lay odds per the standard calculator
convention above.
"""
from __future__ import annotations


def qualifying_lay_stake(back_stake: float, back_odds: float, lay_odds: float, commission: float = 0.0) -> float:
    if lay_odds - commission <= 0:
        raise ValueError("lay_odds - commission must be positive")
    return (back_stake * back_odds) / (lay_odds - commission)


def qualifying_rating_percentage(
    back_odds: float, lay_odds: float, commission: float = 0.0
) -> float:
    """Percentage of the back stake retained after equalizing both outcomes."""
    denominator = lay_odds - commission
    if denominator <= 0:
        raise ValueError("lay_odds - commission must be positive")
    return ((back_odds * (1 - commission)) / denominator) * 100


def free_bet_snr_lay_stake(free_bet_stake: float, back_odds: float, lay_odds: float, commission: float = 0.0) -> float:
    if lay_odds - commission <= 0:
        raise ValueError("lay_odds - commission must be positive")
    return (free_bet_stake * (back_odds - 1)) / (lay_odds - commission)


def free_bet_snr_rating_percentage(back_odds: float, lay_odds: float, commission: float = 0.0) -> float:
    denominator = lay_odds - commission
    if denominator <= 0:
        raise ValueError("lay_odds - commission must be positive")
    return (((back_odds - 1) / denominator) * (1 - commission)) * 100


def lay_liability(lay_stake: float, lay_odds: float) -> float:
    """What you owe the exchange if the lay bet loses (i.e. your back bet wins)."""
    return lay_stake * (lay_odds - 1)


def check_liquidity(required_lay_stake: float, available_liquidity: float | None) -> bool:
    """
    An opportunity is only real if the exchange can actually take the lay
    bet at the quoted price. `available_liquidity` should be the size
    available at the specific price point being used, not total market
    depth across all prices.
    """
    if available_liquidity is None:
        return False
    return required_lay_stake <= available_liquidity
