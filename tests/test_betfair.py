from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from core.exchanges.betfair import BetfairClient
from core.models import Event, Selection


def test_get_market_odds_batches_market_ids_and_preserves_order():
    client = BetfairClient("app-key", "user", "password")
    client.session_token = "session"
    events = [
        Event(
            provider="betfair",
            event_id=str(index),
            name=f"Event {index}",
            sport_key="tennis",
            start_time=datetime(2026, 8, 20, tzinfo=timezone.utc),
            market_id=f"1.{index}",
            selections=[Selection(name="Player", source_id=str(index))],
        )
        for index in range(85)
    ]
    calls: list[list[str]] = []

    async def fake_rpc(method: str, params: dict):
        assert method == "listMarketBook"
        market_ids = params["marketIds"]
        calls.append(market_ids)
        return [
            {
                "marketId": market_id,
                "runners": [
                    {
                        "selectionId": int(market_id.split(".")[1]),
                        "ex": {"availableToLay": [{"price": 2.0, "size": 100.0}]},
                    }
                ],
            }
            for market_id in market_ids
        ]

    client._rpc = fake_rpc  # type: ignore[method-assign]
    try:
        result = asyncio.run(client.get_market_odds(events))
    finally:
        asyncio.run(client.aclose())

    assert [len(batch) for batch in calls] == [40, 40, 5]
    assert [event.market_id for event in result] == [event.market_id for event in events]
    assert all(event.selections[0].lay_odds == 2.0 for event in result)


def test_get_market_odds_skips_events_without_market_ids():
    client = BetfairClient("app-key", "user", "password")
    client.session_token = "session"
    calls = 0

    async def fake_rpc(method: str, params: dict):
        nonlocal calls
        calls += 1
        return []

    client._rpc = fake_rpc  # type: ignore[method-assign]
    event = Event(
        provider="betfair",
        event_id="event",
        name="No market",
        sport_key="tennis",
        start_time=datetime(2026, 8, 20, tzinfo=timezone.utc),
    )
    try:
        result = asyncio.run(client.get_market_odds([event]))
    finally:
        asyncio.run(client.aclose())

    assert result == []
    assert calls == 0
