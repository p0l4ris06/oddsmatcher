from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from core.bankroll_guard import BankrollPolicy
from core.models import Opportunity, OpportunityMode
from core.offer_profiles import load_profiles
from run_daemon import fetch_market_feed, select_alerts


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


def _feed_item(bookmaker: str, back_odds: float, lay_odds: float) -> Opportunity:
    """A £50 qualifying candidate, exactly as fetch_market_feed produces it."""
    lay_stake = 50 * back_odds / (lay_odds - 0.05)
    rating = back_odds * 0.95 / (lay_odds - 0.05) * 100
    return replace(
        _opportunity("soccer"),
        bookmaker=bookmaker,
        back_odds=back_odds,
        lay_odds=lay_odds,
        lay_stake=lay_stake,
        liability=lay_stake * (lay_odds - 1),
        rating_percentage=rating,
        available_liquidity=5000,
        profit=50 * (rating / 100 - 1),
    )


SHIPPED_PROFILES = load_profiles(Path(__file__).parent.parent / "promo_profiles.json")


def test_shipped_ladbrokes_profile_matches_the_api_bookmaker_key():
    alerts, held = select_alerts([_feed_item("ladbrokes_uk", 5.0, 5.1)], SHIPPED_PROFILES)

    assert [alert["profile_name"] for alert in alerts] == ["Ladbrokes £20 Free Bet"]
    assert held == 0


def test_guard_judges_the_free_bet_and_not_the_feeds_qualifying_stake():
    # The £50 qualifying version loses money and needs over £200 of liability;
    # the £10 free bet it stands in for makes a profit and needs about £32.
    alerts, held = select_alerts(
        [_feed_item("coral", 5.0, 5.1)],
        SHIPPED_PROFILES,
        bankroll_policy=BankrollPolicy(exchange_buffer=5),
        available_cash=50,
        exchange_balance=50,
    )

    assert [alert["profile_name"] for alert in alerts] == ["Coral £10 Free Bet"]
    assert alerts[0]["liability"] < 35
    assert held == 0


def test_guard_approves_a_profitable_qualifier_and_still_blocks_unfunded_ones():
    feed = [_feed_item("coral", 2.0, 1.9)]
    policy = BankrollPolicy()

    funded = select_alerts(
        feed, SHIPPED_PROFILES, bankroll_policy=policy, available_cash=100, exchange_balance=100
    )
    unfunded = select_alerts(
        feed, SHIPPED_PROFILES, bankroll_policy=policy, available_cash=100, exchange_balance=10
    )

    assert (len(funded[0]), funded[1]) == (1, 0)
    assert (len(unfunded[0]), unfunded[1]) == (0, 1)
