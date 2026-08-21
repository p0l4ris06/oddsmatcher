"""Drop-in integration pattern for a synchronous scraper/arbitrage loop."""
from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Mapping
from typing import Any

from signal_alerter import adapt_engine_payload_to_alerter, notify_bet

logger = logging.getLogger(__name__)


def find_engine_opportunities() -> Iterable[Mapping[str, Any]]:
    """Replace this placeholder with the existing engine call."""
    return []


def run_scraper_loop() -> None:
    while True:
        try:
            opportunities = find_engine_opportunities()
            for engine_output in opportunities:
                try:
                    alert_payload = adapt_engine_payload_to_alerter(engine_output)
                    queued = notify_bet(alert_payload)
                    if not queued:
                        logger.debug("Signal alert suppressed or queue unavailable")
                except Exception:
                    # Alert configuration, formatting, and queue errors are isolated;
                    # the next opportunity and scraper interval still run.
                    logger.exception("Could not queue Signal alert")
        except Exception:
            logger.exception("Scraper/arbitrage cycle failed")

        time.sleep(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_scraper_loop()
