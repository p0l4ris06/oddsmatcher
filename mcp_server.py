"""FastMCP interface for the Oddsmatcher opportunity engine."""
from __future__ import annotations

from fastmcp import FastMCP

from core.bookmakers.odds_api import TheOddsAPIClient
from core.config import settings
from core.exchanges.betfair import BetfairClient
from core.exchanges.smarkets import SmarketsClient
from core.matcher import find_opportunities
from core.models import OpportunityMode
from core.names import canonical_bookmaker

mcp = FastMCP("Oddsmatcher")


@mcp.tool
async def get_arbs(
    sport: str,
    min_rating: float = 0.0,
    exchange: str = "betfair",
    my_free_bets: list[str] | None = None,
) -> str:
    """Return free-bet SNR opportunities above a minimum rating percentage.

    Args:
        sport: Generic sport name (such as ``soccer``) or a provider sport key.
        min_rating: Exclude opportunities at or below this SNR rating percentage.
        exchange: Exchange provider to query; currently ``betfair`` or ``smarkets``.
        my_free_bets: Optional bookmaker names to include. Empty or omitted includes all.
    """
    exchange_name = exchange.strip().lower()
    if exchange_name not in {"betfair", "smarkets"}:
        return "Unsupported exchange. Choose 'betfair' or 'smarkets'."
    if not settings.odds.the_odds_api_key:
        return "Oddsmatcher is not configured: THE_ODDS_API_KEY is missing."

    bookmaker = TheOddsAPIClient(api_key=settings.odds.the_odds_api_key)
    if exchange_name == "betfair":
        if not settings.betfair.configured:
            await bookmaker.aclose()
            return "Oddsmatcher is not configured: Betfair credentials are missing."
        app_key = settings.betfair.app_key
        username = settings.betfair.username
        password = settings.betfair.password
        assert app_key is not None and username is not None and password is not None
        exchange_client = BetfairClient(
            app_key=app_key,
            username=username,
            password=password,
        )
    else:
        if not settings.smarkets.configured:
            await bookmaker.aclose()
            return "Oddsmatcher is not configured: Smarkets credentials are missing."
        username = settings.smarkets.username
        password = settings.smarkets.password
        assert username is not None and password is not None
        exchange_client = SmarketsClient(username=username, password=password)

    try:
        await exchange_client.login()
        opportunities = await find_opportunities(
            bookmaker=bookmaker,
            exchange=exchange_client,
            sport_key=sport,
            mode=OpportunityMode.FREE_BET_SNR,
            commission=settings.default_commission,
            fuzzy_threshold=settings.fuzzy_match_threshold,
            max_time_delta_minutes=settings.max_event_time_delta_minutes,
        )
    finally:
        await bookmaker.aclose()
        await exchange_client.aclose()

    allowed_bookmakers = {
        canonical_bookmaker(name) for name in (my_free_bets or []) if name.strip()
    }
    profitable = [
        opportunity
        for opportunity in opportunities
        if opportunity.rating_percentage > min_rating
        and (
            not allowed_bookmakers
            or canonical_bookmaker(opportunity.bookmaker) in allowed_bookmakers
        )
    ]
    if not profitable:
        return f"No {sport} SNR opportunities found above {min_rating:.2f}%."

    lines = [
        f"{sport} free-bet SNR opportunities above {min_rating:.2f}%:",
    ]
    for opportunity in profitable:
        lines.extend(
            [
                f"\n{opportunity.event_name} — {opportunity.selection_name}",
                f"SNR rating: {opportunity.rating_percentage:.3f}%",
                f"Back: {opportunity.back_odds:.2f} at {opportunity.bookmaker}",
                f"Lay: {opportunity.lay_odds:.2f} at {opportunity.exchange}",
            ]
        )
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
