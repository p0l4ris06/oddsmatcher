"""Offline profile demo: no real Signal message is sent by default."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.offer_profiles import load_profiles, process_market_feed
from signal_alerter import format_opportunity


def print_notification(opportunity: dict[str, object]) -> bool:
    """Safe demo notifier. Replace with signal_alerter.notify_bet for live use."""
    print(format_opportunity(opportunity))
    print("\n" + "=" * 60 + "\n")
    return True


def demo_profile_filter() -> list[dict[str, object]]:
    market_feed = [
        {
            "event_name": "Arsenal vs Chelsea",
            "market": "Match Odds",
            "competition": "Premier League",
            "start_time": "2026-08-20T19:45:00Z",
            "selection_name": "Draw",
            "bookmaker": "Ladbrokes",
            "exchange": "Smarkets",
            "back_odds": 6.0,
            "lay_odds": 6.2,
            "available_liquidity": 350.0,
        },
        {  # Rejected: bookmaker is not targeted by the Ladbrokes profile.
            "event_name": "Liverpool vs Everton",
            "market": "Match Odds",
            "selection_name": "Draw",
            "bookmaker": "Bet365",
            "exchange": "Smarkets",
            "back_odds": 6.0,
            "lay_odds": 6.2,
            "available_liquidity": 350.0,
        },
        {  # Rejected: back odds are below the profile's 4.5 minimum.
            "event_name": "Leeds vs Burnley",
            "market": "Match Odds",
            "selection_name": "Draw",
            "bookmaker": "Ladbrokes",
            "exchange": "Smarkets",
            "back_odds": 4.0,
            "lay_odds": 4.1,
            "available_liquidity": 350.0,
        },
    ]
    profiles = [
        profile
        for profile in load_profiles(PROJECT_ROOT / "promo_profiles.json")
        if profile.name == "Ladbrokes £20 Free Bet"
    ]
    return process_market_feed(market_feed, profiles, notify=print_notification)


if __name__ == "__main__":
    matches = demo_profile_filter()
    print(f"Matched and notified: {len(matches)} of 3 opportunities")
