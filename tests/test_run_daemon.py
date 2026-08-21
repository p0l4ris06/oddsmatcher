from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from core.models import Opportunity, OpportunityMode
from run_daemon import fetch_market_feed


class FakeBookmaker:
    pass


class FakeExchange:
    pass


def _opportunity(sport: str) -> Opportunity:
    return Opportunity(
        event_name=f"{sport} event",
        selection_name="Selection",
        mode=OpportunityMode.QUALIFYING,
        bookmaker="ladbrokes",
        exchange="betfair",
        back_odds=1.8,
        lay_odds=1.82,
        stake=50,
        lay_stake=49.45,
        liability=40.55,
        rating_percentage=97.9,
        commission=0.05,
        available_liquidity=100,
        liquidity_sufficient=True,
        match_confidence=100,
        start_time=datetime(2026, 8, 20, tzinfo=timezone.utc),
    )


def test_fetch_market_feed_scans_all_configured_sports(monkeypatch):
    calls: list[str] = []

    async def fake_find_opportunities(**kwargs):
        sport = kwargs["sport_key"]
        calls.append(sport)
        return [_opportunity(sport)]

    monkeypatch.setattr("run_daemon.find_opportunities", fake_find_opportunities)

    results = asyncio.run(
        fetch_market_feed(FakeBookmaker(), FakeExchange(), ["soccer", "tennis"])
    )

    assert calls == ["soccer", "tennis"]
    assert [item.event_name for item in results] == ["soccer event", "tennis event"]


def test_fetch_market_feed_continues_when_one_sport_fails(monkeypatch):
    async def fake_find_opportunities(**kwargs):
        sport = kwargs["sport_key"]
        if sport == "soccer":
            raise RuntimeError("provider failure")
        return [_opportunity(sport)]

    monkeypatch.setattr("run_daemon.find_opportunities", fake_find_opportunities)

    results = asyncio.run(
        fetch_market_feed(FakeBookmaker(), FakeExchange(), ["soccer", "tennis"])
    )

    assert [item.event_name for item in results] == ["tennis event"]
