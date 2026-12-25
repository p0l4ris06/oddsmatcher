"""Async client for The Odds API v4.

Generic sport names used by the app (for example ``soccer`` or ``basketball``)
are resolved through the provider's free ``/sports`` discovery endpoint. A
provider-specific key such as ``soccer_epl`` is used directly.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import httpx

from core.bookmakers.base import BookmakerOddsProvider
from core.models import Event, Selection

logger = logging.getLogger(__name__)

BASE_URL = "https://api.the-odds-api.com/v4"


class TheOddsAPIClient(BookmakerOddsProvider):
    name = "the_odds_api"

    def __init__(self, api_key: str, regions: str = "uk", timeout: float = 10.0):
        self.api_key = api_key
        self.regions = regions
        self._client = httpx.AsyncClient(timeout=timeout)
        self._active_sports: list[dict] | None = None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_sports(self) -> list[dict]:
        response = await self._client.get(
            f"{BASE_URL}/sports", params={"apiKey": self.api_key}
        )
        response.raise_for_status()
        sports = response.json()
        self._active_sports = sports
        return sports

    async def _resolve_sport_keys(self, sport_key: str) -> list[str]:
        # Provider keys contain a competition suffix (soccer_epl,
        # basketball_nba, etc.). Keys already in that form need no discovery.
        if "_" in sport_key:
            return [sport_key]

        sports = self._active_sports
        if sports is None:
            sports = await self.list_sports()
        prefix = f"{sport_key.lower()}_"
        return [
            sport["key"]
            for sport in sports
            if sport.get("active", True)
            and str(sport.get("key", "")).lower().startswith(prefix)
        ]

    async def get_odds(self, sport_key: str) -> list[Event]:
        sport_keys = await self._resolve_sport_keys(sport_key)
        if not sport_keys:
            raise ValueError(f"No active The Odds API sport keys found for {sport_key!r}")
        fixture_groups = await asyncio.gather(
            *(self._get_odds_for_key(provider_key) for provider_key in sport_keys)
        )
        return [event for group in fixture_groups for event in group]

    async def _get_odds_for_key(self, sport_key: str) -> list[Event]:
        response = await self._client.get(
            f"{BASE_URL}/sports/{sport_key}/odds",
            params={
                "apiKey": self.api_key,
                "regions": self.regions,
                "markets": "h2h",
                "oddsFormat": "decimal",
            },
        )
        response.raise_for_status()
        remaining = response.headers.get("x-requests-remaining")
        if remaining is not None:
            logger.info("The Odds API: %s credits left after %s", remaining, sport_key)
        fixtures = response.json()

        events: list[Event] = []
        for fixture in fixtures:
            fixture_name = f"{fixture['home_team']} vs {fixture['away_team']}"
            start_time = _parse_iso(fixture["commence_time"])

            for bookmaker in fixture.get("bookmakers", []):
                h2h_market = next(
                    (market for market in bookmaker.get("markets", []) if market["key"] == "h2h"),
                    None,
                )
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
