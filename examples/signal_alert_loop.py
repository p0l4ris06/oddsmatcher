"""Minimal integration example for a synchronous scraper loop."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from signal_alerter import SignalAlerter, SignalConfig

logging.basicConfig(level=logging.INFO)


def mock_find_opportunities() -> list[dict[str, object]]:
    return [
        {
            "event_name": "Arsenal vs Chelsea",
            "market": "Match Odds",
            "mode": "qualifying",
            "selection_name": "Arsenal",
            "rating_percentage": 98.45,
            "start_time": datetime(2026, 8, 20, 19, 45, tzinfo=timezone.utc),
            "bookmaker": "Bet365",
            "back_odds": 2.50,
            "stake": 50.00,
            "exchange": "Betfair",
            "lay_odds": 2.60,
            "lay_stake": 48.08,
            "liability": 76.93,
            "available_liquidity": 200.00,
            "bookmaker_url": "https://www.bet365.com/",
            "exchange_url": "https://www.betfair.com/exchange/plus/",
        }
    ]


def main() -> None:
    # The context manager drains pending alerts during orderly shutdown.
    with SignalAlerter(SignalConfig.from_env()) as alerter:
        for _ in range(3):  # Replace with: while True
            for opportunity in mock_find_opportunities():
                # Returns immediately. Repeated opportunities inside the 15-minute
                # cooldown return False and are not queued again.
                queued = alerter.notify_bet(opportunity)
                logging.info("Signal alert queued=%s", queued)
            time.sleep(5)


if __name__ == "__main__":
    main()
