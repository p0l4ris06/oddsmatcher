"""
The Odds API client (the-odds-api.com) -- async version. A licensed
third-party odds aggregator, used instead of scraping individual bookmaker
SPAs directly.

Free tier: 500 credits/month, no card required, at time of writing. Credit
cost per call = number_of_markets * number_of_regions, so keep `markets`
and `regions` narrow during development. Coverage is roughly 40 mainstream
UK/EU/US soft bookmakers (Bet365, William Hill, DraftKings, FanDuel, etc) --
it does not include Betfair Exchange or sharp books like Pinnacle, which is
fine here since the exchange side is covered separately by the Betfair/
Smarkets clients. Verify current limits and coverage at the-odds-api.com
before relying on them, since aggregator pricing/coverage shifts over time.

Docs: https://the-odds-api.com/liveapi/guides/v4/

Never cached -- these are live prices, and this project only makes one call
per sport per fetch anyway, so there's no redundant-request problem to
optimise away here. What's cheap to reuse is the connection: one
httpx.AsyncClient for the process lifetime instead of a new one per call.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from core.bookmakers.base import BookmakerOddsProvider
from core.models import Event, Selection

BASE_URL = "https://api.the-odds-api.com/v4"


class TheOddsAPIClient(BookmakerOddsProvider):
    name = "the_odds_api"

    def __init__(self, api_key: str, regions: str = "uk", timeout: float = 10.0):
        self.api_key = api_key
        self.regions = regions
        self._client = httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_sports(self) -> list[dict]:
        resp = await self._client.get(f"{BASE_URL}/sports", params={"apiKey": self.api_key})
        resp.raise_for_status()
        return resp.json()

    async def get_odds(self, sport_key: str) -> list[Event]:
        """
        Returns one Event per (fixture, bookmaker) pair -- not one Event per
        fixture -- because downstream you need each bookmaker's own price to
        actually place the qualifying/free bet there. The entity resolver
        matches every one of these against the same exchange event just
        fine, since they share the same name and kickoff time.
        """
        resp = await self._client.get(
            f"{BASE_URL}/sports/{sport_key}/odds",
            params={
                "apiKey": self.api_key,
                "regions": self.regions,
                "markets": "h2h",
                "oddsFormat": "decimal",
            },
        )
        resp.raise_for_status()
        fixtures = resp.json()

        events: list[Event] = []
        for fixture in fixtures:
            fixture_name = f"{fixture['home_team']} vs {fixture['away_team']}"
            start_time = _parse_iso(fixture["commence_time"])

            for bookmaker in fixture.get("bookmakers", []):
                h2h_market = next((m for m in bookmaker.get("markets", []) if m["key"] == "h2h"), None)
                if not h2h_market:
                    continue
                selections = [
                    Selection(name=outcome["name"], back_odds=outcome["price"])
                    for outcome in h2h_market.get("outcomes", [])
                ]
                events.append(
                    Event(
                        provider=bookmaker["key"],
                        event_id=f"{fixture['id']}:{bookmaker['key']}",
                        name=fixture_name,
                        sport_key=sport_key,
                        start_time=start_time,
                        selections=selections,
                    )
                )
        return events


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
