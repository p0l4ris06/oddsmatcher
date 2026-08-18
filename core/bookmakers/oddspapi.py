"""
OddsPapi (oddspapi.io) client -- an alternative to The Odds API, marketed as
covering more bookmakers (including sharp books) on its free tier.

Unverified skeleton: unlike the-odds-api.com integration in this project,
I don't have a confirmed, first-hand read of OddsPapi's actual endpoint
paths, auth scheme, or response shape -- what I found while researching this
was their own marketing/comparison pages, not their API reference. Don't
trust the URL/params below; they're a plausible placeholder shape only.
Before using this: log into your OddsPapi dashboard, get the real API
reference doc, and rewrite get_odds() to match it -- as an async httpx call,
same pattern as core/bookmakers/odds_api.py. Everything else in this
project (entity resolution, math engine, matcher) is provider-agnostic and
will work unchanged once this conforms to BookmakerOddsProvider.
"""
from __future__ import annotations

import httpx

from core.bookmakers.base import BookmakerOddsProvider
from core.models import Event


class OddsPapiClient(BookmakerOddsProvider):
    name = "oddspapi"

    def __init__(self, api_key: str, timeout: float = 10.0):
        self.api_key = api_key
        self._client = httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_odds(self, sport_key: str) -> list[Event]:
        raise NotImplementedError(
            "Fill this in against OddsPapi's actual API reference from your "
            "dashboard -- see the module docstring. Mirror the structure of "
            "core/bookmakers/odds_api.py once you have real endpoint details."
        )
