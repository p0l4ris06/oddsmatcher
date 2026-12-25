from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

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


def _market(index: int, start: datetime) -> dict:
    return {
        "marketId": f"1.{index}",
        "marketStartTime": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "event": {"id": str(index), "name": f"Home {index} v Away {index}"},
        "runners": [{"selectionId": index, "runnerName": f"Home {index}"}],
    }


def _list_events_against(markets: list[dict], *sport_keys: str):
    """Run list_events against a fake catalogue that honours the request's filters."""
    client = BetfairClient("app-key", "user", "password")
    client.session_token = "session"
    requests: list[dict] = []

    async def fake_rpc(method: str, params: dict):
        assert method == "listMarketCatalogue"
        requests.append(params)
        window = params["filter"]["marketStartTime"]
        inside = [
            m for m in markets if window["from"] <= m["marketStartTime"][:19] + "Z" <= window["to"]
        ]
        if params.get("sort") == "FIRST_TO_START":
            inside.sort(key=lambda m: m["marketStartTime"])
        return inside[: params["maxResults"]]

    async def run():
        try:
            return [await client.list_events(key) for key in sport_keys]
        finally:
            await client.aclose()

    client._rpc = fake_rpc  # type: ignore[method-assign]
    return asyncio.run(run()), requests


def test_list_events_finds_a_late_kickoff_behind_hundreds_of_other_markets():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    markets = [_market(i, now + timedelta(hours=1, seconds=i)) for i in range(600)]
    markets.append(_market(9999, now + timedelta(hours=30)))

    (events,), requests = _list_events_against(markets, "soccer")

    assert "9999" in {event.event_id for event in events}
    assert len(events) == 601
    assert len(requests) == 1


def test_list_events_pages_past_one_full_response_without_duplicates():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    markets = [_market(i, now + timedelta(hours=1, seconds=i)) for i in range(2300)]

    (events,), requests = _list_events_against(markets, "soccer")

    assert len(events) == len({event.market_id for event in events}) == 2300
    assert len(requests) == 3


def test_list_events_ignores_started_and_distant_fixtures():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    markets = [
        _market(1, now - timedelta(hours=1)),
        _market(2, now + timedelta(hours=1)),
        _market(3, now + timedelta(days=30)),
    ]

    (events,), _ = _list_events_against(markets, "soccer")

    assert [event.event_id for event in events] == ["2"]


def test_list_events_stops_and_warns_when_a_page_makes_no_progress(caplog):
    kickoff = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=1)
    markets = [_market(i, kickoff) for i in range(1500)]

    (events,), requests = _list_events_against(markets, "soccer")

    assert len(events) == 1000
    assert len(requests) == 2
    assert "incomplete" in caplog.text


def test_league_keys_use_the_soccer_event_type_and_share_one_listing():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    markets = [_market(1, now + timedelta(hours=1))]

    results, requests = _list_events_against(markets, "soccer_epl", "soccer_efl_champ")

    assert [len(events) for events in results] == [1, 1]
    assert [request["filter"]["eventTypeIds"] for request in requests] == [["1"]]
