from __future__ import annotations

from abc import ABC, abstractmethod

from core.models import Event


class BookmakerOddsProvider(ABC):
    """Common interface so matcher.py doesn't care which aggregator it's talking to."""

    name: str

    @abstractmethod
    async def get_odds(self, sport_key: str) -> list[Event]:
        """Return events with back-odds-populated selections for a sport. Never cached -- prices must be fresh."""

    async def aclose(self) -> None:
        """Release any held connections. Override if the client holds an httpx.AsyncClient."""
        return None
