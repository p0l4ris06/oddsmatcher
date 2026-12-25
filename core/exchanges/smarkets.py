"""Async Smarkets HTTP Trading API v3 client.

Implements the documented read-only flow used by the matcher:

* ``POST /v3/sessions/`` for a rolling 30-minute session token.
* ``GET /v3/events/`` followed by event markets and market contracts.
* ``GET /v3/markets/{ids}/quotes/`` for uncached prices and liquidity.

No order-placement operations are implemented. Event/market/contract listings
are cached briefly; quotes are always fetched live. Smarkets expresses prices
as probability basis points and quantities as total-payout units, so this
module converts them to decimal odds and stake-currency liquidity.

Official reference: https://docs.smarkets.com/
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from urllib.parse import parse_qsl

import httpx

from core.cache import TTLCache
from core.exchanges.base import ExchangeClient
from core.models import Event, Selection
from core.names import exchange_sport

BASE_URL = "https://api.smarkets.com/v3"
EVENT_LIST_CACHE_TTL_SECONDS = 300

# The matcher uses provider-neutral sport names. Smarkets' legacy event type
# filter uses these documented identifiers.
SPORT_EVENT_TYPES = {
    "soccer": "football_match",
    "football": "football_match",
    "tennis": "tennis_match",
    "golf": "golf_match",
    "cricket": "cricket_match",
    "rugby_union": "rugby_union_match",
    "horse_racing": "horse_racing_race",
    "american_football": "american_football_match",
    "boxing": "boxing_match",
}

# Head-to-head / match-result markets corresponding to the bookmaker h2h feed.
MATCH_ODDS_MARKET_TYPES = {"WINNER", "WINNER_2_WAY", "WINNER_3_WAY"}


class SmarketsClient(ExchangeClient):
    name = "smarkets"

    def __init__(self, username: str, password: str, timeout: float = 10.0):
        self.username = username
        self.password = password
        self.session_token: str | None = None
        self._pending_mfa_token: str | None = None
        self._client = httpx.AsyncClient(timeout=timeout)
        self._event_cache = TTLCache(ttl_seconds=EVENT_LIST_CACHE_TTL_SECONDS)

    async def login(self) -> None:
        response = await self._client.post(
            f"{BASE_URL}/sessions/",
            json={"username": self.username, "password": self.password},
        )
        response.raise_for_status()
        body = response.json()
        token = body.get("token")
        if not token:
            raise RuntimeError("Smarkets login response did not contain a session token")
        if body.get("verify") or body.get("factor") in {"totp", "nemid"}:
            self._pending_mfa_token = token
            raise RuntimeError(
                "Smarkets MFA verification is required; call verify_mfa() with a TOTP code"
            )
        self.session_token = token

    async def verify_mfa(self, code: str) -> None:
        """Complete the documented TOTP second step after ``login()`` requests it."""
        if not self._pending_mfa_token:
            raise RuntimeError("No pending Smarkets MFA login to verify")
        response = await self._client.post(
            f"{BASE_URL}/sessions/verify/",
            json={"token": self._pending_mfa_token, "code": code},
        )
        response.raise_for_status()
        body = response.json()
        token = body.get("token")
        if not token or body.get("verify") or body.get("factor") in {"totp", "nemid"}:
            raise RuntimeError("Smarkets MFA verification did not complete login")
        self.session_token = token
        self._pending_mfa_token = None

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        if not self.session_token:
            raise RuntimeError("Call login() before making API requests")
        return {"Authorization": f"Session-Token {self.session_token}"}

    async def list_events(self, sport_key: str) -> list[Event]:
        sport_key = exchange_sport(sport_key)
        cached = self._event_cache.get(sport_key)
        if cached is not None:
            return cached

        event_type = SPORT_EVENT_TYPES.get(sport_key, sport_key)
        raw_events = await self._get_all_events(event_type)
        raw_events = [event for event in raw_events if event.get("bettable", False)]
        if not raw_events:
            self._event_cache.set(sport_key, [])
            return []

        markets = await self._get_markets([str(event["id"]) for event in raw_events])
        winner_market_by_event: dict[str, dict] = {}
        for market in markets:
            market_type = (market.get("market_type") or {}).get("name")
            if market_type not in MATCH_ODDS_MARKET_TYPES:
                continue
            if market.get("state") not in {"open", "live"}:
                continue
            winner_market_by_event.setdefault(str(market["event_id"]), market)

        selected_markets = list(winner_market_by_event.values())
        contracts = await self._get_contracts([str(market["id"]) for market in selected_markets])
        contracts_by_market: dict[str, list[Selection]] = {}
        for contract in contracts:
            contracts_by_market.setdefault(str(contract["market_id"]), []).append(
                Selection(name=contract["name"], source_id=str(contract["id"]))
            )

        events: list[Event] = []
        for item in raw_events:
            market = winner_market_by_event.get(str(item["id"]))
            start_time = _parse_iso(item.get("start_datetime"))
            if market is None or start_time is None:
                continue
            market_id = str(market["id"])
            selections = contracts_by_market.get(market_id, [])
            if not selections:
                continue
            events.append(
                Event(
                    provider="smarkets",
                    event_id=str(item["id"]),
                    name=item.get("name", ""),
                    sport_key=sport_key,
                    start_time=start_time,
                    market_id=market_id,
                    selections=selections,
                )
            )

        self._event_cache.set(sport_key, events)
        return events

    async def _get_all_events(self, event_type: str) -> list[dict]:
        params = httpx.QueryParams(
            [
                ("type", event_type),
                ("state", "upcoming"),
                ("state", "live"),
                ("limit", "1000"),
                ("sort", "id"),
            ]
        )
        events: list[dict] = []
        while True:
            response = await self._client.get(
                f"{BASE_URL}/events/", params=params, headers=self._headers()
            )
            response.raise_for_status()
            body = response.json()
            events.extend(body.get("events", []))
            next_page = (body.get("pagination") or {}).get("next_page")
            if not next_page:
                return events
            params = httpx.QueryParams(
                parse_qsl(next_page.lstrip("?"), keep_blank_values=True)
            )

    async def _get_markets(self, event_ids: list[str]) -> list[dict]:
        markets: list[dict] = []
        for ids in _chunks(event_ids, 50):
            response = await self._client.get(
                f"{BASE_URL}/events/{','.join(ids)}/markets/",
                headers=self._headers(),
            )
            response.raise_for_status()
            markets.extend(response.json().get("markets", []))
        return markets

    async def _get_contracts(self, market_ids: list[str]) -> list[dict]:
        contracts: list[dict] = []
        for ids in _chunks(market_ids, 100):
            response = await self._client.get(
                f"{BASE_URL}/markets/{','.join(ids)}/contracts/",
                headers=self._headers(),
            )
            response.raise_for_status()
            contracts.extend(response.json().get("contracts", []))
        return contracts

    async def get_market_odds(self, events: list[Event]) -> list[Event]:
        events_by_market = {str(event.market_id): event for event in events if event.market_id}
        if not events_by_market:
            return []

        quotes: dict[str, dict] = {}
        for market_ids in _chunks(list(events_by_market), 200):
            response = await self._client.get(
                f"{BASE_URL}/markets/{','.join(market_ids)}/quotes/",
                headers=self._headers(),
            )
            response.raise_for_status()
            quotes.update(response.json())

        result: list[Event] = []
        for event in events:
            fresh_event = copy.copy(event)
            fresh_selections = [copy.copy(selection) for selection in event.selections]
            for selection in fresh_selections:
                book = quotes.get(str(selection.source_id), {})
                bids = book.get("bids", [])
                offers = book.get("offers", [])
                if bids:
                    best_bid = max(bids, key=lambda tick: tick["price"])
                    selection.lay_odds = _decimal_odds(best_bid["price"])
                    selection.available_to_lay = _stake_from_quantity(
                        best_bid["quantity"], best_bid["price"]
                    )
                if offers:
                    best_offer = min(offers, key=lambda tick: tick["price"])
                    selection.back_odds = _decimal_odds(best_offer["price"])
            fresh_event.selections = fresh_selections
            result.append(fresh_event)
        return result


def _chunks(values: list[str], size: int):
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _decimal_odds(price: int) -> float:
    return 10000.0 / price


def _stake_from_quantity(quantity: int, price: int) -> float:
    return quantity * price / 100_000_000.0


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
