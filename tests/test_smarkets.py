import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from core.exchanges.smarkets import SmarketsClient


BASE = "https://api.smarkets.com"


def _client(handler):
    client = SmarketsClient("user@example.com", "secret")
    asyncio.run(client._client.aclose())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0)
    return client


def test_login_uses_documented_payload_and_session_token_header():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["json"] = __import__("json").loads(request.content)
        return httpx.Response(201, json={"token": "abc123", "stop": "2026-08-18T20:00:00Z"})

    client = _client(handler)
    try:
        asyncio.run(client.login())
        assert seen == {
            "method": "POST",
            "url": f"{BASE}/v3/sessions/",
            "json": {"username": "user@example.com", "password": "secret"},
        }
        assert client._headers() == {"Authorization": "Session-Token abc123"}
    finally:
        asyncio.run(client.aclose())


def test_login_rejects_incomplete_mfa_flow():
    def handler(request):
        return httpx.Response(
            201,
            json={"token": "pending", "stop": "2026-08-18T20:00:00Z", "verify": True, "factor": "totp"},
        )

    client = _client(handler)
    try:
        with pytest.raises(RuntimeError, match="MFA verification"):
            asyncio.run(client.login())
    finally:
        asyncio.run(client.aclose())


def test_lists_events_then_winner_markets_and_contracts():
    requests = []

    def handler(request):
        requests.append(request)
        path = request.url.path
        if path == "/v3/events/":
            return httpx.Response(
                200,
                json={
                    "events": [
                        {
                            "id": "10",
                            "name": "Arsenal vs Chelsea",
                            "start_datetime": "2026-08-20T15:00:00Z",
                            "bettable": True,
                        },
                        {
                            "id": "11",
                            "name": "Not bettable",
                            "start_datetime": "2026-08-20T16:00:00Z",
                            "bettable": False,
                        },
                    ],
                    "pagination": {"next_page": None},
                },
            )
        if path == "/v3/events/10/markets/":
            return httpx.Response(
                200,
                json={
                    "markets": [
                        {"id": "20", "event_id": "10", "state": "open", "market_type": {"name": "WINNER_3_WAY"}},
                        {"id": "21", "event_id": "10", "state": "open", "market_type": {"name": "OVER_UNDER"}},
                    ]
                },
            )
        if path == "/v3/markets/20/contracts/":
            return httpx.Response(
                200,
                json={
                    "contracts": [
                        {"id": "30", "market_id": "20", "name": "Arsenal"},
                        {"id": "31", "market_id": "20", "name": "Draw"},
                        {"id": "32", "market_id": "20", "name": "Chelsea"},
                    ]
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    client = _client(handler)
    client.session_token = "token"
    try:
        events = asyncio.run(client.list_events("soccer"))
    finally:
        asyncio.run(client.aclose())

    assert len(events) == 1
    assert events[0].event_id == "10"
    assert events[0].market_id == "20"
    assert events[0].start_time == datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc)
    assert [(s.source_id, s.name) for s in events[0].selections] == [
        ("30", "Arsenal"),
        ("31", "Draw"),
        ("32", "Chelsea"),
    ]
    event_query = requests[0].url.params
    assert event_query.get_list("type") == ["football_match"]
    assert event_query.get_list("state") == ["upcoming", "live"]


def test_quotes_are_converted_from_probability_and_quantity_units():
    def handler(request):
        assert request.url.path == "/v3/markets/20/quotes/"
        assert request.headers["Authorization"] == "Session-Token token"
        return httpx.Response(
            200,
            json={
                "30": {
                    "bids": [{"price": 4000, "quantity": 250000}],
                    "offers": [{"price": 5000, "quantity": 400000}],
                }
            },
        )

    client = _client(handler)
    client.session_token = "token"
    from core.models import Event, Selection

    original = Event(
        provider="smarkets",
        event_id="10",
        name="Arsenal vs Chelsea",
        sport_key="soccer",
        start_time=datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc),
        market_id="20",
        selections=[Selection(name="Arsenal", source_id="30")],
    )
    try:
        result = asyncio.run(client.get_market_odds([original]))
    finally:
        asyncio.run(client.aclose())

    priced = result[0].selections[0]
    assert priced.lay_odds == pytest.approx(2.5)  # 10000 / best bid probability
    assert priced.back_odds == pytest.approx(2.0)  # 10000 / best offer probability
    assert priced.available_to_lay == pytest.approx(10.0)  # quantity * bid price / 1e8
    assert original.selections[0].lay_odds is None
