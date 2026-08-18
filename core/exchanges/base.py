from __future__ import annotations

from abc import ABC, abstractmethod

from core.models import Event


class ExchangeClient(ABC):
    """Common interface so matcher.py doesn't care which exchange it's talking to."""

    name: str

    @abstractmethod
    async def login(self) -> None:
        """Authenticate and cache whatever session token subsequent calls need."""

    @abstractmethod
    async def list_events(self, sport_key: str) -> list[Event]:
        """
        Return upcoming events for a sport, with market_id set but odds not
        yet populated. Implementations may cache this (fixture listings
        change slowly) -- callers must not rely on the returned Event objects
        being mutated by get_market_odds; treat them as read-only.
        """

    @abstractmethod
    async def get_market_odds(self, events: list[Event]) -> list[Event]:
        """
        Given events from list_events, fetch current back/lay prices and
        available-to-lay liquidity for each selection. Returns NEW Event
        objects carrying fresh Selection data -- never mutates the input
        events in place, so a cached list_events() result stays safe to
        share across concurrent callers.
        """

    async def aclose(self) -> None:
        """Release any held connections. Override if the client holds an httpx.AsyncClient."""
        return None
