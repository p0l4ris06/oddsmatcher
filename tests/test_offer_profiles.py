from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.offer_profiles import (
    AlertProfile,
    calculate_snr,
    filter_opportunities,
    load_profiles,
    process_market_feed,
)
from signal_alerter import format_opportunity


def test_calculate_snr_matches_requested_formulas():
    result = calculate_snr(
        free_bet_stake=20,
        back_odds=6.0,
        lay_odds=6.2,
        exchange_commission=0.02,
    )

    expected_lay_stake = (20 * (6.0 - 1)) / (6.2 - 0.02)
    expected_profit = expected_lay_stake * (1 - 0.02)
    assert result.lay_stake == pytest.approx(expected_lay_stake)
    assert result.guaranteed_profit == pytest.approx(expected_profit)
    assert result.retention_percentage == pytest.approx(expected_profit / 20 * 100)
    assert result.liability == pytest.approx(expected_lay_stake * (6.2 - 1))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"free_bet_stake": 0, "back_odds": 6, "lay_odds": 6.2, "exchange_commission": 0.02},
        {"free_bet_stake": 20, "back_odds": 1, "lay_odds": 6.2, "exchange_commission": 0.02},
        {"free_bet_stake": 20, "back_odds": 6, "lay_odds": 1, "exchange_commission": 0.02},
        {"free_bet_stake": 20, "back_odds": 6, "lay_odds": 6.2, "exchange_commission": 1},
    ],
)
def test_calculate_snr_rejects_invalid_inputs(kwargs):
    with pytest.raises(ValueError):
        calculate_snr(**kwargs)


def test_profile_loader_reads_json_and_rejects_unknown_types(tmp_path: Path):
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "name": "Ladbrokes £20 FB",
                        "enabled": True,
                        "type": "FREE_BET_SNR",
                        "target_bookmakers": ["Ladbrokes"],
                        "stake": 20,
                        "min_back_odds": 4.5,
                        "max_back_odds": 8,
                        "min_retention_percentage": 75,
                        "min_exchange_liquidity": 20,
                        "require_liability_coverage": True,
                        "exchange_commission": 0.02,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    profiles = load_profiles(path)
    assert profiles[0].name == "Ladbrokes £20 FB"
    assert profiles[0].target_bookmakers == ("Ladbrokes",)

    path.write_text(
        json.dumps({"profiles": [{"name": "bad", "type": "BONUS"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="type"):
        load_profiles(path)


def test_free_bet_profile_filters_bookmaker_odds_retention_and_liquidity():
    profile = AlertProfile(
        name="Ladbrokes £20 FB",
        type="FREE_BET_SNR",
        target_bookmakers=("Ladbrokes",),
        stake=20,
        min_back_odds=4.5,
        max_back_odds=8,
        min_retention_percentage=75,
        min_exchange_liquidity=20,
        require_liability_coverage=True,
        exchange_commission=0.02,
    )
    feed = [
        _market("good", "Ladbrokes", 6.0, 6.2, 350),
        _market("wrong bookie", "Coral", 6.0, 6.2, 350),
        _market("odds too low", "Ladbrokes", 4.0, 4.1, 350),
        _market("retention too low", "Ladbrokes", 4.5, 7.0, 350),
        _market("liquidity too low", "Ladbrokes", 6.0, 6.2, 10),
        _market("liability uncovered", "Ladbrokes", 6.0, 6.2, 50),
    ]

    matched = filter_opportunities(feed, [profile])

    assert [item["event_name"] for item in matched] == ["good"]
    assert matched[0]["profile_name"] == "Ladbrokes £20 FB"
    assert matched[0]["mode"] == "FREE_BET_SNR"
    assert matched[0]["stake"] == 20
    assert matched[0]["profit"] == pytest.approx(15.8576051779)
    assert matched[0]["rating_percentage"] == pytest.approx(79.2880258899)


def test_all_bookmakers_profile_and_qualifying_rating():
    profile = AlertProfile(
        name="Any qualifier",
        type="QUALIFYING_BET",
        target_bookmakers=("ALL",),
        min_back_odds=1.5,
        max_back_odds=2.0,
        min_rating_percentage=97,
        min_exchange_liquidity=40,
    )
    feed = [
        {
            **_market("qualifier", "Bet365", 1.8, 1.82, 100),
            "mode": "QUALIFYING_BET",
            "rating_percentage": 98.1,
            "lay_stake": 49,
            "liability": 40.18,
            "stake": 50,
        }
    ]
    assert len(filter_opportunities(feed, [profile])) == 1


def test_process_market_feed_notifies_only_matching_entries():
    profile = AlertProfile(
        name="Ladbrokes £20 FB",
        type="FREE_BET_SNR",
        target_bookmakers=("Ladbrokes",),
        stake=20,
        min_back_odds=4.5,
        max_back_odds=8,
        min_retention_percentage=75,
        min_exchange_liquidity=20,
        require_liability_coverage=True,
        exchange_commission=0.02,
    )
    notified = []
    feed = [
        _market("matches", "Ladbrokes", 6.0, 6.2, 350),
        _market("does not match", "Coral", 6.0, 6.2, 350),
    ]

    matched = process_market_feed(feed, [profile], notify=notified.append)

    assert len(matched) == 1
    assert notified == matched


def test_free_bet_signal_template_matches_execution_requirements():
    opportunity = _market("Arsenal vs Chelsea", "Ladbrokes", 6.0, 6.2, 350)
    opportunity.update(
        {
            "mode": "FREE_BET_SNR",
            "stake": 20,
            "lay_stake": 16.13,
            "liability": 83.88,
            "rating_percentage": 78.5,
            "profit": 15.70,
        }
    )
    message = format_opportunity(opportunity)

    assert message.startswith("🎁 FREE BET SNR — Ladbrokes")
    assert "⚽ Arsenal vs Chelsea — Draw" in message
    assert "📊 Retention: 78.5% | Profit: £15.70 on £20.00 FB" in message
    assert "🔵 Back: Ladbrokes @ 6.00 (Use Free Bet)" in message
    assert "🔴 Lay: Smarkets @ 6.20 | Lay: £16.13" in message
    assert "🛡️ Liability: £83.88 | Liquidity: £350.00" in message
    assert "📱 Back: https://example.test/bookmaker" in message
    assert "📱 Lay: https://example.test/exchange" in message


def _market(
    event: str,
    bookmaker: str,
    back_odds: float,
    lay_odds: float,
    liquidity: float,
) -> dict[str, object]:
    return {
        "event_name": event,
        "market": "Match Odds",
        "selection_name": "Draw",
        "bookmaker": bookmaker,
        "exchange": "Smarkets",
        "back_odds": back_odds,
        "lay_odds": lay_odds,
        "available_liquidity": liquidity,
        "bookmaker_url": "https://example.test/bookmaker",
        "exchange_url": "https://example.test/exchange",
    }
