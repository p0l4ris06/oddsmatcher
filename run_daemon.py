#!/usr/bin/env python3
"""Long-running opportunity filter and Signal notification daemon.

Replace ``fetch_market_feed`` with the existing scraper/engine call. Environment
is loaded by SignalConfig.from_env(); SIGNAL_GROUP_ID is preferred, with
SIGNAL_RECIPIENT retained only as a backwards-compatible direct-message target.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import Iterable
from datetime import datetime

from core.bankroll_guard import BankrollPolicy, assess_opportunities
from core.bookmakers.odds_api import TheOddsAPIClient
from core.config import settings
from core.exchanges.betfair import BetfairClient
from core.matcher import find_opportunities
from core.models import Opportunity, OpportunityMode
from core.offer_profiles import AlertProfile, filter_opportunities, load_profiles
from signal_alerter import SignalAlerter, SignalConfig

logger = logging.getLogger(__name__)


class DaemonMetrics:
    """Track daemon health metrics for monitoring."""

    def __init__(self):
        self.cycles_completed = 0
        self.cycles_failed = 0
        self.total_opportunities_found = 0
        self.total_alerts_sent = 0
        self.total_alerts_filtered = 0
        self.last_cycle_duration = 0.0
        self.last_cycle_time: datetime | None = None
        self.last_error: str | None = None
        self.start_time = datetime.now()

    def record_cycle(self, duration: float, opportunities: int, alerts_sent: int, alerts_filtered: int, error: str | None = None):
        self.cycles_completed += 1
        self.last_cycle_duration = duration
        self.last_cycle_time = datetime.now()
        self.total_opportunities_found += opportunities
        self.total_alerts_sent += alerts_sent
        self.total_alerts_filtered += alerts_filtered
        self.last_error = error
        if error:
            self.cycles_failed += 1

    def get_summary(self) -> dict:
        return {
            "uptime_seconds": (datetime.now() - self.start_time).total_seconds(),
            "cycles_completed": self.cycles_completed,
            "cycles_failed": self.cycles_failed,
            "success_rate": (
                (self.cycles_completed - self.cycles_failed) / self.cycles_completed * 100
                if self.cycles_completed > 0 else 0
            ),
            "total_opportunities_found": self.total_opportunities_found,
            "total_alerts_sent": self.total_alerts_sent,
            "total_alerts_filtered": self.total_alerts_filtered,
            "last_cycle_duration": self.last_cycle_duration,
            "last_cycle_time": self.last_cycle_time.isoformat() if self.last_cycle_time else None,
            "last_error": self.last_error,
        }


metrics = DaemonMetrics()
_shutdown = False


async def fetch_market_feed(
    bookmaker: TheOddsAPIClient,
    exchange: BetfairClient,
    sports: Iterable[str],
) -> list[Opportunity]:
    """Fetch qualifying opportunities for each sport without aborting the cycle."""
    opportunities: list[Opportunity] = []
    for sport in sports:
        try:
            opportunities.extend(
                await find_opportunities(
                    bookmaker=bookmaker,
                    exchange=exchange,
                    sport_key=sport,
                    mode=OpportunityMode.QUALIFYING,
                    stake=float(os.getenv("QUALIFYING_STAKE", "50")),
                    commission=settings.default_commission,
                    fuzzy_threshold=settings.fuzzy_match_threshold,
                    max_time_delta_minutes=settings.max_event_time_delta_minutes,
                )
            )
        except Exception:
            logger.exception("Odds fetch failed for sport %s", sport)
    return opportunities


def select_alerts(
    feed: Iterable[Opportunity],
    profiles: Iterable[AlertProfile],
    *,
    bankroll_policy: BankrollPolicy | None = None,
    available_cash: float = 0.0,
    exchange_balance: float = 0.0,
    open_liability: float = 0.0,
) -> tuple[list[dict], int]:
    """Return the alerts to send and how many the bankroll guard held back.

    The guard runs after profile matching because a free-bet profile replaces
    the feed's stake, liability and profit with the free bet's own figures.
    """
    matches = filter_opportunities(feed, profiles)
    if bankroll_policy is None:
        return matches, 0

    decisions = assess_opportunities(
        matches,
        available_cash=available_cash,
        exchange_balance=exchange_balance,
        open_liability=open_liability,
        policy=bankroll_policy,
    )
    approved = []
    for match, decision in zip(matches, decisions):
        if decision.approved:
            approved.append(match)
        else:
            logger.debug("Bankroll guard rejected %s: %s", match["selection_name"], decision.reason)
    return approved, len(matches) - len(approved)


async def run_daemon_async(poll_seconds: float | None = None) -> None:
    global _shutdown

    config = SignalConfig.from_env()
    profiles_path = os.getenv("PROMO_PROFILES_PATH", "promo_profiles.json")
    interval = poll_seconds or float(os.getenv("SCRAPER_INTERVAL_SECONDS", "300"))
    sports = tuple(
        sport.strip()
        for sport in os.getenv("ODDS_SPORTS", "soccer_epl").split(",")
        if sport.strip()
    )
    profiles = load_profiles(profiles_path)

    # Bankroll guard config from env
    bankroll_enabled = os.getenv("BANKROLL_GUARD_ENABLED", "false").lower() == "true"
    bankroll_policy = None
    available_cash = 0.0
    exchange_balance = 0.0
    open_liability = 0.0

    if bankroll_enabled:
        try:
            available_cash = float(os.getenv("BANKROLL_AVAILABLE_CASH", "100"))
            exchange_balance = float(os.getenv("BANKROLL_EXCHANGE_BALANCE", "200"))
            open_liability = float(os.getenv("BANKROLL_OPEN_LIABILITY", "0"))
            exchange_buffer = float(os.getenv("BANKROLL_EXCHANGE_BUFFER", "20"))
            max_open_liability = float(os.getenv("BANKROLL_MAX_OPEN_LIABILITY", "150"))
            require_positive_profit = os.getenv("BANKROLL_REQUIRE_POSITIVE_PROFIT", "true").lower() == "true"

            bankroll_policy = BankrollPolicy(
                exchange_buffer=exchange_buffer,
                max_open_liability=max_open_liability if max_open_liability > 0 else None,
                require_positive_profit=require_positive_profit,
            )
            logger.info("Bankroll guard enabled with cash=%.2f, exchange=%.2f, buffer=%.2f",
                       available_cash, exchange_balance, exchange_buffer)
        except ValueError as e:
            logger.error("Invalid bankroll guard config: %s", e)
            bankroll_enabled = False

    if not settings.odds.the_odds_api_key:
        raise RuntimeError("THE_ODDS_API_KEY is required")
    if not settings.betfair.configured:
        raise RuntimeError("Betfair credentials are required")

    bookmaker = TheOddsAPIClient(api_key=settings.odds.the_odds_api_key)
    exchange = BetfairClient(
        app_key=settings.betfair.app_key or "",
        username=settings.betfair.username or "",
        password=settings.betfair.password or "",
    )
    await exchange.login()

    if config.group_id:
        logger.info(
            "Signal daemon target: Group ID %s (group routing active; push requires a sender account different from the receiving phone)",
            config.group_id,
        )
    else:
        logger.warning(
            "Signal daemon target: direct number %s (legacy fallback; Note to Self may be silent)",
            config.recipient,
        )
    logger.info("Live odds polling active for %s every %.0f seconds", ", ".join(sports), interval)

    def signal_handler(signum, frame):
        global _shutdown
        logger.info("Received signal %s, shutting down gracefully...", signum)
        _shutdown = True

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        with SignalAlerter(config) as alerter:
            while not _shutdown:
                cycle_start = time.monotonic()
                error = None
                feed = []
                alerts_sent = 0
                alerts_filtered = 0
                try:
                    feed = await fetch_market_feed(bookmaker, exchange, sports)

                    alerts, alerts_filtered = select_alerts(
                        feed,
                        profiles,
                        bankroll_policy=bankroll_policy,
                        available_cash=available_cash,
                        exchange_balance=exchange_balance,
                        open_liability=open_liability,
                    )
                    for alert in alerts:
                        alerter.notify_bet(alert)
                        alerts_sent += 1
                    logger.info("Polling cycle: %d candidates, %d held by bankroll guard, %d alerts sent",
                               len(feed), alerts_filtered, alerts_sent)
                except Exception as e:
                    error = str(e)
                    logger.exception("Polling cycle failed")

                cycle_duration = time.monotonic() - cycle_start
                metrics.record_cycle(cycle_duration, len(feed), alerts_sent,
                                    alerts_filtered, error)

                # Log metrics every 10 cycles
                if metrics.cycles_completed % 10 == 0:
                    logger.info("Daemon metrics: %s", metrics.get_summary())

                # Sleep until next interval, but check shutdown flag
                sleep_time = max(0, interval - cycle_duration)
                for _ in range(int(sleep_time)):
                    if _shutdown:
                        break
                    await asyncio.sleep(1)
                if sleep_time % 1 > 0:
                    await asyncio.sleep(sleep_time % 1)
    finally:
        logger.info("Final daemon metrics: %s", metrics.get_summary())
        await bookmaker.aclose()
        await exchange.aclose()


def run_daemon(poll_seconds: float | None = None) -> None:
    asyncio.run(run_daemon_async(poll_seconds))


def configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs complete request URLs, including The Odds API's query-string key.
    logging.getLogger("httpx").setLevel(logging.WARNING)


if __name__ == "__main__":
    configure_logging()
    run_daemon()