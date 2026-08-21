"""Offline verification suite for signal_alerter (never contacts Signal)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest

import signal_alerter
from signal_alerter import (
    SignalAlerter,
    SignalConfig,
    adapt_engine_payload_to_alerter,
    format_opportunity,
)


@pytest.fixture
def opportunity() -> dict[str, object]:
    return {
        "event_name": "Arsenal vs Chelsea",
        "market": "Match Odds",
        "mode": "qualifying",
        "selection_name": "Arsenal",
        "rating_percentage": 98.45,
        "profit": 4.25,
        "start_time": datetime(2026, 8, 20, 19, 45, tzinfo=timezone.utc),
        "bookmaker": "Bet365",
        "back_odds": 2.50,
        "stake": 50.00,
        "exchange": "Betfair",
        "lay_odds": 2.60,
        "lay_stake": 48.08,
        "liability": 76.93,
        "available_liquidity": 200.00,
        "bookmaker_url": "https://example.test/bookmaker",
        "exchange_url": "https://example.test/exchange",
    }


def config(**overrides: object) -> SignalConfig:
    values: dict[str, object] = {
        "sender": "+441111111111",
        "recipient": "+442222222222",
        "retry_backoff": 0,
    }
    values.update(overrides)
    return SignalConfig(**values)  # type: ignore[arg-type]


def test_formatter_tolerates_missing_optional_fields_and_none(opportunity):
    minimal = {
        "event_name": opportunity["event_name"],
        "selection_name": opportunity["selection_name"],
        "mode": opportunity["mode"],
        "rating_percentage": 0,
        "profit": 0,
        "bookmaker": opportunity["bookmaker"],
        "back_odds": opportunity["back_odds"],
        "stake": opportunity["stake"],
        "exchange": opportunity["exchange"],
        "lay_odds": opportunity["lay_odds"],
        "lay_stake": opportunity["lay_stake"],
        "liability": opportunity["liability"],
        "available_liquidity": None,
    }

    message = format_opportunity(minimal)

    assert "0.0%" in message
    assert "Profit: £0.00" in message
    assert "Liquidity: N/A" in message
    assert "📱 Back: https://www.bet365.com/#/AC/B1/C1/D13/E0/F2/" in message
    assert "📱 Lay: https://www.betfair.com/exchange/plus/football" in message


def test_adapter_maps_legacy_engine_keys_without_mutating_input():
    engine_output = {
        "event": "Arsenal vs Chelsea",
        "market_type": "Match Odds",
        "bet_type": "qualifying",
        "selection": "Arsenal",
        "rating": 98.45,
        "expected_profit": 4.25,
        "kickoff": "2026-08-20T19:45:00Z",
        "bookmaker_name": "Bet365",
        "back_price": 2.5,
        "back_stake": 50,
        "exchange_name": "Betfair",
        "lay_price": 2.6,
        "recommended_lay_stake": 48.08,
        "lay_liability": 76.93,
        "liquidity": 200,
        "bookmaker_link": "https://example.test/back",
        "exchange_link": "https://example.test/lay",
        "unrelated": "preserved only in source",
    }

    adapted = adapt_engine_payload_to_alerter(engine_output)

    assert adapted == {
        "event_name": "Arsenal vs Chelsea",
        "market": "Match Odds",
        "mode": "qualifying",
        "selection_name": "Arsenal",
        "rating_percentage": 98.45,
        "profit": 4.25,
        "start_time": "2026-08-20T19:45:00Z",
        "bookmaker": "Bet365",
        "back_odds": 2.5,
        "stake": 50,
        "exchange": "Betfair",
        "lay_odds": 2.6,
        "lay_stake": 48.08,
        "liability": 76.93,
        "available_liquidity": 200,
        "bookmaker_url": "https://example.test/back",
        "exchange_url": "https://example.test/lay",
    }
    assert engine_output["event"] == "Arsenal vs Chelsea"


def test_duplicate_is_suppressed_but_different_market_is_sent(opportunity):
    requests: list[dict[str, object]] = []
    alerter = SignalAlerter(config(cooldown_seconds=900), send_func=requests.append)
    try:
        assert alerter.notify_bet(opportunity) is True
        assert alerter.notify_bet(dict(opportunity)) is False
        other_market = dict(opportunity, market="Both Teams To Score")
        assert alerter.notify_bet(other_market) is True
        assert alerter.flush(timeout=1)
    finally:
        alerter.close()

    assert len(requests) == 2


def test_identical_opportunity_is_sent_again_after_ttl(monkeypatch, opportunity):
    timestamps = [100.0, 116.0]
    monkeypatch.setattr(
        signal_alerter.time,
        "monotonic",
        lambda: timestamps.pop(0) if timestamps else 116.0,
    )
    requests: list[dict[str, object]] = []
    alerter = SignalAlerter(config(cooldown_seconds=15), send_func=requests.append)
    try:
        assert alerter.notify_bet(opportunity) is True
        assert alerter.notify_bet(opportunity) is True
        # Avoid flush(), which also reads the patched monotonic clock.
        alerter._queue.join()
    finally:
        alerter.close(timeout=0)

    assert len(requests) == 2


def test_hanging_transport_does_not_block_caller(opportunity):
    entered = threading.Event()
    release = threading.Event()

    def hanging_send(_payload):
        entered.set()
        release.wait(5)  # Simulated five-second socket stall in worker thread.

    alerter = SignalAlerter(config(), send_func=hanging_send)
    started = time.perf_counter()
    try:
        assert alerter.notify_bet(opportunity) is True
        elapsed = time.perf_counter() - started
        assert elapsed < 0.1
        assert entered.wait(1)
    finally:
        release.set()
        alerter.close()


def test_timeout_is_logged_and_worker_survives(caplog, opportunity):
    attempts = 0

    def timeout_send(_payload):
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("simulated timeout")

    alerter = SignalAlerter(config(), send_func=timeout_send)
    with caplog.at_level(logging.ERROR, logger="signal_alerter"):
        try:
            assert alerter.notify_bet(opportunity)
            assert alerter.flush(timeout=1)
            second = dict(opportunity, market="Correct Score")
            assert alerter.notify_bet(second)
            assert alerter.flush(timeout=1)
        finally:
            alerter.close()

    assert attempts == 2
    assert caplog.text.count("Signal alert delivery failed after retries") == 2


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("connection refused"),
        httpx.HTTPStatusError(
            "server error",
            request=httpx.Request("POST", "http://127.0.0.1:8080/v2/send"),
            response=httpx.Response(500),
        ),
    ],
)
def test_connection_and_server_failures_do_not_escape_worker(
    caplog, opportunity, failure
):
    def fail(_payload):
        raise failure

    alerter = SignalAlerter(config(), send_func=fail)
    with caplog.at_level(logging.ERROR, logger="signal_alerter"):
        try:
            assert alerter.notify_bet(opportunity)
            assert alerter.flush(timeout=1)
        finally:
            alerter.close()

    assert "Signal alert delivery failed after retries" in caplog.text
