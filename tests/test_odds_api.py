import asyncio
import json

import httpx

from core.bookmakers.odds_api import TheOddsAPIClient


def test_generic_sport_discovers_active_provider_keys_and_combines_odds():
    requested_paths = []

    def handler(request):
        requested_paths.append(request.url.path)
        if request.url.path == "/v4/sports":
            return httpx.Response(
                200,
                json=[
                    {"key": "soccer_epl", "group": "Soccer", "active": True},
                    {"key": "soccer_spain_la_liga", "group": "Soccer", "active": True},
                    {"key": "soccer_old_competition", "group": "Soccer", "active": False},
                    {"key": "basketball_nba", "group": "Basketball", "active": True},
                ],
            )
        if request.url.path.startswith("/v4/sports/soccer_"):
            key = request.url.path.split("/")[3]
            return httpx.Response(
                200,
                json=[
                    {
                        "id": key,
                        "home_team": "Arsenal",
                        "away_team": "Chelsea",
                        "commence_time": "2026-08-20T15:00:00Z",
                        "bookmakers": [
                            {
                                "key": "bet365",
                                "markets": [
                                    {
                                        "key": "h2h",
                                        "outcomes": [
                                            {"name": "Arsenal", "price": 2.5},
                                            {"name": "Chelsea", "price": 3.0},
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            )
        raise AssertionError(f"unexpected request {request.url}")

    client = TheOddsAPIClient("key")
    asyncio.run(client._client.aclose())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        events = asyncio.run(client.get_odds("soccer"))
    finally:
        asyncio.run(client.aclose())

    assert {event.sport_key for event in events} == {"soccer_epl", "soccer_spain_la_liga"}
    assert len(events) == 2
    assert "/v4/sports/soccer_old_competition/odds" not in requested_paths
    assert "/v4/sports/basketball_nba/odds" not in requested_paths


def test_provider_specific_sport_key_skips_discovery():
    def handler(request):
        assert request.url.path == "/v4/sports/soccer_epl/odds"
        return httpx.Response(200, json=[])

    client = TheOddsAPIClient("key")
    asyncio.run(client._client.aclose())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        assert asyncio.run(client.get_odds("soccer_epl")) == []
    finally:
        asyncio.run(client.aclose())
