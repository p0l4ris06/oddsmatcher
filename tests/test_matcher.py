"""
End-to-end pipeline test using fake bookmaker/exchange providers, so it runs
with no network access and no API keys -- just proving the wiring between
entity_resolution, math_engine, and matcher.find_opportunities is correct.

Fakes are async (matching the real ExchangeClient/BookmakerOddsProvider
interfaces); each test drives the coroutine with asyncio.run() rather than
adding a pytest-asyncio dependency for two tests.
"""
import asyncio
from datetime import datetime, timezone

from core.bookmakers.base import BookmakerOddsProvider
from core.exchanges.base import ExchangeClient
from core.matcher import find_opportunities
from core.models import Event, OpportunityMode, Selection

KICKOFF = datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc)


class FakeBookmaker(BookmakerOddsProvider):
    name = "fake_bookmaker"

    async def get_odds(self, sport_key: str) -> list[Event]:
        return [
            Event(
                provider="bet365",
                event_id="fixture-1:bet365",
                name="Arsenal vs Chelsea",
                sport_key=sport_key,
                start_time=KICKOFF,
                selections=[
                    Selection(name="Arsenal", back_odds=2.5),
                    Selection(name="Chelsea", back_odds=3.2),
                    Selection(name="Draw", back_odds=3.4),
                ],
            )
        ]


class FakeExchange(ExchangeClient):
    name = "fake_exchange"

    async def login(self) -> None:
        pass

    async def list_events(self, sport_key: str) -> list[Event]:
        return [
            Event(
                provider="betfair",
                event_id="fixture-1",
                name="Arsenal v Chelsea",
                sport_key=sport_key,
                start_time=KICKOFF,
                market_id="1.234",
            )
        ]

    async def get_market_odds(self, events: list[Event]) -> list[Event]:
        fresh = []
        for event in events:
            copy_ = Event(
                provider=event.provider,
                event_id=event.event_id,
                name=event.name,
                sport_key=event.sport_key,
                start_time=event.start_time,
                market_id=event.market_id,
                selections=[
                    Selection(name="Arsenal", lay_odds=2.6, available_to_lay=200.0),
                    Selection(name="Chelsea", lay_odds=3.3, available_to_lay=5.0),  # deliberately thin
                    Selection(name="Draw", lay_odds=3.5, available_to_lay=100.0),
                ],
            )
            fresh.append(copy_)
        return fresh


def test_find_opportunities_end_to_end():
    results = asyncio.run(
        find_opportunities(
            bookmaker=FakeBookmaker(),
            exchange=FakeExchange(),
            sport_key="soccer",
            mode=OpportunityMode.QUALIFYING,
            stake=50.0,
            commission=0.05,
        )
    )

    assert len(results) == 3
    names = {r.selection_name for r in results}
    assert names == {"Arsenal", "Chelsea", "Draw"}

    # Results must be ranked best-rating-first using the commission-aware
    # equalized return for each back/lay pair.
    assert [r.selection_name for r in results] == ["Draw", "Chelsea", "Arsenal"]
    assert results[0].rating_percentage == max(r.rating_percentage for r in results)

    # Chelsea's exchange liquidity (5.0) is well short of the lay stake a
    # £50 back bet at these odds requires -- must be flagged, not silently allowed.
    chelsea = next(r for r in results if r.selection_name == "Chelsea")
    assert chelsea.liquidity_sufficient is False
    assert chelsea.lay_stake > chelsea.available_liquidity


def test_min_liquidity_only_filters_thin_markets():
    results = asyncio.run(
        find_opportunities(
            bookmaker=FakeBookmaker(),
            exchange=FakeExchange(),
            sport_key="soccer",
            mode=OpportunityMode.QUALIFYING,
            stake=50.0,
            commission=0.05,
            min_liquidity_only=True,
        )
    )
    assert all(r.liquidity_sufficient for r in results)
    assert "Chelsea" not in {r.selection_name for r in results}


def test_concurrent_fetch_does_not_serialize_bookmaker_and_exchange_calls():
    """
    Regression check for the actual point of this optimisation pass: the
    bookmaker and exchange fetches should run concurrently, not back-to-back.
    Each fake sleeps briefly to simulate network latency; if matcher.py
    accidentally went back to awaiting them sequentially, this test's total
    time would double and it would fail the wall-clock assertion.
    """
    import time

    class SlowBookmaker(BookmakerOddsProvider):
        name = "slow_bookmaker"

        async def get_odds(self, sport_key: str) -> list[Event]:
            await asyncio.sleep(0.2)
            return []

    class SlowExchange(ExchangeClient):
        name = "slow_exchange"

        async def login(self) -> None:
            pass

        async def list_events(self, sport_key: str) -> list[Event]:
            await asyncio.sleep(0.2)
            return []

        async def get_market_odds(self, events: list[Event]) -> list[Event]:
            return events

    start = time.monotonic()
    asyncio.run(
        find_opportunities(
            bookmaker=SlowBookmaker(),
            exchange=SlowExchange(),
            sport_key="soccer",
        )
    )
    elapsed = time.monotonic() - start

    # Concurrent: ~0.2s. Sequential would be ~0.4s+. 0.35s leaves headroom
    # for scheduler jitter while still catching a regression to sequential.
    assert elapsed < 0.35


def test_prices_only_matched_fixtures_and_each_one_once():
    requested: list[list[str]] = []

    class TwoBookmakers(FakeBookmaker):
        async def get_odds(self, sport_key: str) -> list[Event]:
            first = (await super().get_odds(sport_key))[0]
            second = (await super().get_odds(sport_key))[0]
            second.provider = "coral"
            return [first, second]

    class BusyExchange(FakeExchange):
        async def list_events(self, sport_key: str) -> list[Event]:
            matched = await super().list_events(sport_key)
            unrelated = [
                Event("betfair", f"x{i}", f"Town {i} v City {i}", sport_key, KICKOFF, market_id=f"9.{i}")
                for i in range(50)
            ]
            return unrelated + matched

        async def get_market_odds(self, events: list[Event]) -> list[Event]:
            requested.append([event.market_id for event in events])
            return await super().get_market_odds(events)

    results = asyncio.run(find_opportunities(TwoBookmakers(), BusyExchange(), "soccer_epl"))

    assert requested == [["1.234"]]
    assert {r.bookmaker for r in results} == {"bet365", "coral"}
    assert len(results) == 6


def test_profit_matches_the_result_of_either_outcome():
    for mode in OpportunityMode:
        results = asyncio.run(
            find_opportunities(FakeBookmaker(), FakeExchange(), "soccer", mode=mode, stake=10.0)
        )
        for r in results:
            stake_lost = 0 if mode == OpportunityMode.FREE_BET_SNR else r.stake
            back_wins = r.stake * (r.back_odds - 1) - r.liability
            lay_wins = r.lay_stake * (1 - r.commission) - stake_lost
            assert abs(r.profit - back_wins) < 0.03
            assert abs(r.profit - lay_wins) < 0.03
