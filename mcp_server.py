"""FastMCP interface for the Oddsmatcher opportunity engine."""
from __future__ import annotations

from fastmcp import FastMCP

from core.bookmakers.odds_api import TheOddsAPIClient
from core.config import settings
from core.exchanges.betfair import BetfairClient
from core.matcher import find_opportunities
from core.models import OpportunityMode

mcp = FastMCP("Oddsmatcher")


@mcp.tool
async def get_arbs(sport: str, min_rating: float = 0.0) -> str:
    """Return free-bet SNR opportunities above a minimum rating percentage.

    Args:
        sport: Generic sport name (such as ``soccer``) or a provider sport key.
        min_rating: Exclude opportunities at or below this SNR rating percentage.
    """
    if not settings.odds.the_odds_api_key:
        return "Oddsmatcher is not configured: THE_ODDS_API_KEY is missing."
    if not settings.betfair.configured:
        return "Oddsmatcher is not configured: Betfair credentials are missing."

    bookmaker = TheOddsAPIClient(api_key=settings.odds.the_odds_api_key)
    app_key = settings.betfair.app_key
    username = settings.betfair.username
    password = settings.betfair.password
    assert app_key is not None and username is not None and password is not None
    exchange = BetfairClient(
        app_key=app_key,
        username=username,
        password=password,
    )
    try:
        await exchange.login()
        opportunities = await find_opportunities(
            bookmaker=bookmaker,
            exchange=exchange,
            sport_key=sport,
            mode=OpportunityMode.FREE_BET_SNR,
            commission=settings.default_commission,
            fuzzy_threshold=settings.fuzzy_match_threshold,
            max_time_delta_minutes=settings.max_event_time_delta_minutes,
        )
    finally:
        await bookmaker.aclose()
        await exchange.aclose()

    profitable = [
        opportunity
        for opportunity in opportunities
        if opportunity.rating_percentage > min_rating
    ]
    if not profitable:
        return f"No {sport} SNR opportunities found above {min_rating:.2f}%."

    lines = [
        f"{sport} free-bet SNR opportunities above {min_rating:.2f}%:",
    ]
    lines.extend(
        (
            f"- {opportunity.event_name} — {opportunity.selection_name} at "
            f"{opportunity.bookmaker}: {opportunity.rating_percentage:.3f}% SNR "
            f"(back {opportunity.back_odds:.2f}, lay {opportunity.lay_odds:.2f} "
            f"on {opportunity.exchange})"
        )
        for opportunity in profitable
    )
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
