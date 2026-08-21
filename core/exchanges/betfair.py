"""
Betfair Exchange API (API-NG) client -- async version.

Uses only the official, documented endpoints under developer.betfair.com --
no scraping, no DOM rendering. Requires:

  * A funded, KYC-verified Betfair account.
  * An Application Key from https://developer.betfair.com (a free "Delayed"
    key works for development; a "Live" key for real prices/betting carries
    a one-off ~£499 activation fee, debited from your Betfair account).

Reference: https://developer.betfair.com/en/get-started/
Field names below match the API-NG spec as documented there -- confirm
against the live reference if Betfair has changed anything, since this is
a third-party integration against a service Anthropic doesn't control.

This client uses interactive (username/password) login, the simpler of the
two supported flows. Betfair's docs also describe certificate-based login
(identitysso-cert.betfair.com) as the more robust option for unattended
production bots; swap login() for a certlogin call plus your self-signed
cert if you go down that route.

Performance notes:
  * Holds one httpx.AsyncClient for the process lifetime (connection/TLS
    reuse across calls) instead of opening a new connection per request --
    call aclose() on shutdown.
  * Caches listMarketCatalogue results per sport for a short TTL, since
    fixture/market listings change far less often than prices do.
  * Never caches listMarketBook (prices/liquidity) -- that's always fetched
    fresh, and get_market_odds returns new Event/Selection objects rather
    than mutating its input, so the cached catalogue stays safe to share
    across concurrent requests.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

import httpx

from core.cache import TTLCache
from core.exchanges.base import ExchangeClient
from core.models import Event, Selection

IDENTITY_LOGIN_URL = "https://identitysso.betfair.com/api/login"
BETTING_URL = "https://api.betfair.com/exchange/betting/json-rpc/v1"

# Commonly used event type IDs. Not exhaustive -- call list_event_types() for
# the live, authoritative mapping if a sport you need isn't here.
EVENT_TYPE_IDS = {
    "soccer": "1",
    "tennis": "2",
    "golf": "3",
    "cricket": "4",
    "rugby_union": "5",
    "boxing": "6",
    "horse_racing": "7",
    "american_football": "8",
}

CATALOGUE_CACHE_TTL_SECONDS = 300  # fixtures/markets move slowly; 5 min is conservative
MARKET_BOOK_BATCH_SIZE = 40  # safely below Betfair's request-weight/data ceiling


class BetfairClient(ExchangeClient):
    name = "betfair"

    def __init__(self, app_key: str, username: str, password: str, timeout: float = 10.0):
        self.app_key = app_key
        self.username = username
        self.password = password
        self.session_token: str | None = None
        self._client = httpx.AsyncClient(timeout=timeout)
        self._catalogue_cache = TTLCache(ttl_seconds=CATALOGUE_CACHE_TTL_SECONDS)

    async def login(self) -> None:
        headers = {
            "X-Application": self.app_key,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }
        resp = await self._client.post(
            IDENTITY_LOGIN_URL,
            data={"username": self.username, "password": self.password},
            headers=headers,
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("status") != "SUCCESS":
            raise RuntimeError(f"Betfair login failed: {body}")
        self.session_token = body["token"]

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _rpc(self, method: str, params: dict) -> dict | list:
        if not self.session_token:
            raise RuntimeError("Call login() before making API requests")
        headers = {
            "X-Application": self.app_key,
            "X-Authentication": self.session_token,
            "Content-Type": "application/json",
        }
        payload = {
            "jsonrpc": "2.0",
            "method": f"SportsAPING/v1.0/{method}",
            "params": params,
            "id": 1,
        }
        resp = await self._client.post(BETTING_URL, json=payload, headers=headers)
        resp.raise_for_status()
        body = resp.json()
        if "error" in body:
            raise RuntimeError(f"Betfair API error calling {method}: {body['error']}")
        return body["result"]

    async def list_event_types(self) -> list[dict]:
        """Live, authoritative sport -> eventTypeId mapping, per Betfair's account/region."""
        return await self._rpc("listEventTypes", {"filter": {}})

    async def list_events(self, sport_key: str) -> list[Event]:
        cached = self._catalogue_cache.get(sport_key)
        if cached is not None:
            return cached

        event_type_id = EVENT_TYPE_IDS.get(sport_key, sport_key)
        catalogue = await self._rpc(
            "listMarketCatalogue",
            {
                "filter": {
                    "eventTypeIds": [event_type_id],
                    "marketTypeCodes": ["MATCH_ODDS"],
                },
                "marketProjection": ["EVENT", "RUNNER_DESCRIPTION", "MARKET_START_TIME"],
                "maxResults": 200,
            },
        )
        events: list[Event] = []
        for market in catalogue:
            event_info = market["event"]
            start = market.get("marketStartTime") or event_info.get("openDate")
            events.append(
                Event(
                    provider="betfair",
                    event_id=event_info["id"],
                    name=event_info["name"],
                    sport_key=sport_key,
                    start_time=_parse_betfair_time(start),
                    market_id=market["marketId"],
                    selections=[
                        Selection(name=r["runnerName"], source_id=str(r["selectionId"]))
                        for r in market.get("runners", [])
                    ],
                )
            )
        self._catalogue_cache.set(sport_key, events)
        return events

    async def get_market_odds(self, events: list[Event]) -> list[Event]:
        market_ids = [e.market_id for e in events if e.market_id]
        if not market_ids:
            return []

        books: list[dict] = []
        for start in range(0, len(market_ids), MARKET_BOOK_BATCH_SIZE):
            batch = market_ids[start : start + MARKET_BOOK_BATCH_SIZE]
            batch_books = await self._rpc(
                "listMarketBook",
                {
                    "marketIds": batch,
                    "priceProjection": {"priceData": ["EX_BEST_OFFERS"]},
                },
            )
            books.extend(batch_books)
        books_by_market = {b["marketId"]: b for b in books}

        # Build fresh Event/Selection objects rather than mutating the
        # (possibly cached, possibly shared) input events in place.
        result: list[Event] = []
        for event in events:
            book = books_by_market.get(event.market_id)
            fresh_event = copy.copy(event)
            fresh_selections = [copy.copy(s) for s in event.selections]

            if book:
                runners_by_id = {r["selectionId"]: r for r in book.get("runners", [])}
                for selection in fresh_selections:
                    runner = runners_by_id.get(int(selection.source_id)) if selection.source_id else None
                    if not runner:
                        continue
                    ex = runner.get("ex", {})
                    backs = ex.get("availableToBack", [])
                    lays = ex.get("availableToLay", [])
                    if backs:
                        selection.back_odds = backs[0]["price"]
                    if lays:
                        selection.lay_odds = lays[0]["price"]
                        selection.available_to_lay = lays[0]["size"]

            fresh_event.selections = fresh_selections
            result.append(fresh_event)
        return result


def _parse_betfair_time(value: str) -> datetime:
    # Betfair returns ISO 8601 UTC timestamps like "2026-08-20T14:00:00.000Z"
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
