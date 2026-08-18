"""
Smarkets Trading API client -- async version. Official REST API at
api.smarkets.com.

Requires a verified Smarkets account with API access approved (a one-off
~£150 admin fee applies; you apply via the API Request Form referenced at
https://help.smarkets.com/hc/en-gb/articles/34697834941085). Full reference:
https://docs.smarkets.com/

Confidence note: this integration is less battle-tested than the Betfair
one in this project. Smarkets' terminology is opposite to Betfair's in one
important way -- "bid" = available-to-lay from a backer's perspective and
"offer" = available-to-back -- and their interactive docs describe the
session route in Swagger-UI terms rather than a plain HTTP spec. Confirm the
exact login method/payload and the events/markets listing routes against
the live reference at docs.smarkets.com before relying on this in
production; treat what's below as a structurally-correct starting point,
not a verified-working client the way the Betfair one is.

Performance notes: same pattern as the Betfair client -- one long-lived
httpx.AsyncClient for connection reuse, and a short TTL cache on event
listings only (never on quotes/prices).
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from core.cache import TTLCache
from core.exchanges.base import ExchangeClient
from core.models import Event, Selection

BASE_URL = "https://api.smarkets.com/v3"
EVENT_LIST_CACHE_TTL_SECONDS = 300


class SmarketsClient(ExchangeClient):
    name = "smarkets"

    def __init__(self, username: str, password: str, timeout: float = 10.0):
        self.username = username
        self.password = password
        self.session_token: str | None = None
        self._client = httpx.AsyncClient(timeout=timeout)
        self._event_cache = TTLCache(ttl_seconds=EVENT_LIST_CACHE_TTL_SECONDS)

    async def login(self) -> None:
        resp = await self._client.post(
            f"{BASE_URL}/sessions/",
            json={"username": self.username, "password": self.password},
        )
        resp.raise_for_status()
        self.session_token = resp.json()["token"]

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict:
        if not self.session_token:
            raise RuntimeError("Call login() before making API requests")
        return {"Authorization": f"Session-Token {self.session_token}"}

    async def list_events(self, sport_key: str) -> list[Event]:
        cached = self._event_cache.get(sport_key)
        if cached is not None:
            return cached

        # TODO verify exact filter params against docs.smarkets.com -- this
        # assumes a `type` query param scopes events by sport, consistent
        # with the events/markets hierarchy Smarkets documents.
        resp = await self._client.get(
            f"{BASE_URL}/events/",
            params={"type": sport_key},
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()

        events: list[Event] = []
        for item in data.get("events", []):
            markets = item.get("markets", [])
            market_id = markets[0]["id"] if markets else None
            events.append(
                Event(
                    provider="smarkets",
                    event_id=item["id"],
                    name=item.get("name", ""),
                    sport_key=sport_key,
                    start_time=_parse_iso(item.get("start_datetime")),
                    market_id=market_id,
                )
            )
        self._event_cache.set(sport_key, events)
        return events

    async def get_market_odds(self, events: list[Event]) -> list[Event]:
        result: list[Event] = []
        for event in events:
            if not event.market_id:
                result.append(event)
                continue

            resp = await self._client.get(
                f"{BASE_URL}/markets/{event.market_id}/quotes/",
                headers=self._headers(),
            )
            resp.raise_for_status()
            quotes = resp.json().get("quotes", [])

            selections = []
            for q in quotes:
                # bid = available-to-lay (from a backer's view), offer = available-to-back
                bid = q.get("bid") or {}
                offer = q.get("offer") or {}
                selections.append(
                    Selection(
                        name=q.get("contract_name", q.get("contract_id", "")),
                        source_id=str(q.get("contract_id")),
                        back_odds=offer.get("price"),
                        lay_odds=bid.get("price"),
                        available_to_lay=bid.get("volume"),
                    )
                )

            # Fresh Event object -- does not mutate the (possibly cached) input.
            fresh_event = Event(
                provider=event.provider,
                event_id=event.event_id,
                name=event.name,
                sport_key=event.sport_key,
                start_time=event.start_time,
                market_id=event.market_id,
                selections=selections,
            )
            result.append(fresh_event)
        return result


def _parse_iso(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
