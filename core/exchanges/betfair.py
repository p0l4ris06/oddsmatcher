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

Rate limiting:
  * Implements exponential backoff with jitter for transient failures
  * Respects Retry-After headers on 429/503 responses
  * Circuit breaker pattern to avoid hammering a failing service
  * Request weight limits: sum(Weight) * number of market IDs <= 200 per request
"""
from __future__ import annotations

import asyncio
import copy
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING

import httpx

from core.cache import TTLCache
from core.exchanges.base import ExchangeClient
from core.models import Event, Selection
from core.names import exchange_sport

if TYPE_CHECKING:
    from httpx import Response

IDENTITY_LOGIN_URL = "https://identitysso.betfair.com/api/login"
logger = logging.getLogger(__name__)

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
CATALOGUE_PAGE_SIZE = 1000  # Betfair's maximum; the projections used below have zero weight
MAX_CATALOGUE_PAGES = 5
DEFAULT_LOOKAHEAD_HOURS = 72.0
MARKET_BOOK_BATCH_SIZE = 40  # safely below Betfair's request-weight/data ceiling

# Rate limit configuration
MAX_RETRIES = 5
BASE_BACKOFF_SECONDS = 0.5
MAX_BACKOFF_SECONDS = 30.0
JITTER_FACTOR = 0.1  # 10% jitter
CIRCUIT_BREAKER_THRESHOLD = 5  # consecutive failures before opening circuit
CIRCUIT_BREAKER_RESET_SECONDS = 60  # time before attempting to close circuit


class BetfairClient(ExchangeClient):
    name = "betfair"

    def __init__(
        self,
        app_key: str,
        username: str,
        password: str,
        timeout: float = 10.0,
        lookahead_hours: float = DEFAULT_LOOKAHEAD_HOURS,
    ):
        self.app_key = app_key
        self.username = username
        self.password = password
        self.lookahead_hours = lookahead_hours
        self.session_token: str | None = None
        self._client = httpx.AsyncClient(timeout=timeout)
        self._catalogue_cache = TTLCache(ttl_seconds=CATALOGUE_CACHE_TTL_SECONDS)
        # Circuit breaker state
        self._consecutive_failures = 0
        self._circuit_open_until: float = 0.0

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

        # Check circuit breaker
        if time.monotonic() < self._circuit_open_until:
            raise RuntimeError(
                f"Circuit breaker open for Betfair API; retry after "
                f"{self._circuit_open_until - time.monotonic():.1f}s"
            )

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

        last_exception: Exception | None = None
        for attempt in range(MAX_RETRIES):
            try:
                resp = await self._client.post(BETTING_URL, json=payload, headers=headers)

                # Handle rate limiting (429) and service unavailable (503)
                if resp.status_code in (429, 503):
                    # Respect Retry-After header if present
                    retry_after = self._get_retry_after(resp)
                    if retry_after is not None:
                        wait_time = retry_after
                    else:
                        # Exponential backoff with jitter
                        wait_time = min(
                            BASE_BACKOFF_SECONDS * (2 ** attempt) + random.uniform(0, JITTER_FACTOR),
                            MAX_BACKOFF_SECONDS,
                        )
                    await asyncio.sleep(wait_time)
                    continue

                resp.raise_for_status()
                body = resp.json()

                # Handle API-level errors (e.g., TOO_MUCH_DATA, INVALID_SESSION_INFORMATION)
                if "error" in body:
                    error_data = body["error"]
                    error_code = error_data.get("code", "")
                    # Some error codes should trigger a retry
                    if error_code in (
                        "TOO_MUCH_DATA",
                        "SERVICE_BUSY",
                        "TIMEOUT",
                        "INTERNAL_ERROR",
                    ):
                        wait_time = min(
                            BASE_BACKOFF_SECONDS * (2 ** attempt) + random.uniform(0, JITTER_FACTOR),
                            MAX_BACKOFF_SECONDS,
                        )
                        await asyncio.sleep(wait_time)
                        continue
                    raise RuntimeError(
                        f"Betfair API error calling {method}: {error_data}"
                    )

                # Success - reset consecutive failures
                self._consecutive_failures = 0
                return body["result"]

            except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as e:
                last_exception = e
                # Increment consecutive failures for circuit breaker
                self._consecutive_failures += 1
                if self._consecutive_failures >= CIRCUIT_BREAKER_THRESHOLD:
                    self._circuit_open_until = time.monotonic() + CIRCUIT_BREAKER_RESET_SECONDS
                    raise RuntimeError(
                        f"Circuit breaker opened after {self._consecutive_failures} "
                        f"consecutive failures; will retry after "
                        f"{CIRCUIT_BREAKER_RESET_SECONDS}s"
                    )

                # Exponential backoff with jitter for network/timeout errors
                wait_time = min(
                    BASE_BACKOFF_SECONDS * (2 ** attempt) + random.uniform(0, JITTER_FACTOR),
                    MAX_BACKOFF_SECONDS,
                )
                await asyncio.sleep(wait_time)

        # All retries exhausted
        self._consecutive_failures += 1
        if self._consecutive_failures >= CIRCUIT_BREAKER_THRESHOLD:
            self._circuit_open_until = time.monotonic() + CIRCUIT_BREAKER_RESET_SECONDS
        raise RuntimeError(
            f"Betfair API call {method} failed after {MAX_RETRIES} attempts: {last_exception}"
        )

    def _get_retry_after(self, response: httpx.Response) -> float | None:
        """Extract Retry-After header value in seconds."""
        retry_after = response.headers.get("Retry-After")
        if not retry_after:
            return None
        try:
            # Retry-After can be seconds (integer) or HTTP-date
            return float(retry_after)
        except ValueError:
            # Try parsing as HTTP-date
            try:
                dt = parsedate_to_datetime(retry_after)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
            except Exception:
                return None

    async def list_event_types(self) -> list[dict]:
        """Live, authoritative sport -> eventTypeId mapping, per Betfair's account/region."""
        return await self._rpc("listEventTypes", {"filter": {}})

    async def list_events(self, sport_key: str) -> list[Event]:
        sport = exchange_sport(sport_key)
        cached = self._catalogue_cache.get(sport)
        if cached is not None:
            return cached

        events: list[Event] = []
        for market in await self._list_upcoming_markets(EVENT_TYPE_IDS.get(sport, sport)):
            event_info = market["event"]
            start = market.get("marketStartTime") or event_info.get("openDate")
            events.append(
                Event(
                    provider="betfair",
                    event_id=event_info["id"],
                    name=event_info["name"],
                    sport_key=sport,
                    start_time=_parse_betfair_time(start),
                    market_id=market["marketId"],
                    selections=[
                        Selection(name=r["runnerName"], source_id=str(r["selectionId"]))
                        for r in market.get("runners", [])
                    ],
                )
            )
        self._catalogue_cache.set(sport, events)
        return events

    async def _list_upcoming_markets(self, event_type_id: str) -> list[dict]:
        """Every match-odds market starting inside the lookahead window, soonest first.

        listMarketCatalogue has no page token, so each further page starts from
        the last kickoff seen and repeated markets are dropped by ID.
        """
        page_start = datetime.now(timezone.utc)
        window_end = page_start + timedelta(hours=self.lookahead_hours)
        markets: dict[str, dict] = {}

        for _ in range(MAX_CATALOGUE_PAGES):
            page = await self._rpc(
                "listMarketCatalogue",
                {
                    "filter": {
                        "eventTypeIds": [event_type_id],
                        "marketTypeCodes": ["MATCH_ODDS"],
                        "marketStartTime": {
                            "from": _format_betfair_time(page_start),
                            "to": _format_betfair_time(window_end),
                        },
                    },
                    "marketProjection": ["EVENT", "RUNNER_DESCRIPTION", "MARKET_START_TIME"],
                    "sort": "FIRST_TO_START",
                    "maxResults": CATALOGUE_PAGE_SIZE,
                },
            )
            seen_before = len(markets)
            markets.update((market["marketId"], market) for market in page)
            if len(page) < CATALOGUE_PAGE_SIZE:
                return list(markets.values())
            if len(markets) == seen_before:
                break
            last = page[-1]
            page_start = _parse_betfair_time(
                last.get("marketStartTime") or last["event"]["openDate"]
            )

        logger.warning(
            "Betfair fixture list for event type %s is incomplete after %d markets",
            event_type_id,
            len(markets),
        )
        return list(markets.values())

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


def _format_betfair_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
