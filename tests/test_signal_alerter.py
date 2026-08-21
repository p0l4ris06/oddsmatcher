from datetime import datetime, timezone
import threading

import httpx
import pytest

from signal_alerter import (
    SignalAlerter,
    SignalConfig,
    format_opportunity,
    notify_via_hermes_cli,
)


@pytest.fixture
def opportunity():
    return {
        "event_name": "Arsenal vs Chelsea",
        "market": "Match Odds",
        "mode": "qualifying",
        "selection_name": "Arsenal",
        "rating_percentage": 98.45,
        "start_time": datetime(2026, 8, 20, 19, 45, tzinfo=timezone.utc),
        "bookmaker": "Bet365",
        "back_odds": 2.5,
        "stake": 50.0,
        "exchange": "Betfair",
        "lay_odds": 2.6,
        "lay_stake": 48.08,
        "liability": 76.93,
        "available_liquidity": 200.0,
        "bookmaker_url": "https://example.test/bookmaker",
        "exchange_url": "https://example.test/exchange",
    }


def test_format_opportunity_is_mobile_friendly_and_puts_links_last(opportunity):
    text = format_opportunity(opportunity)

    assert text.startswith("🚨 MATCHED BET QUALIFYING 98.5% MATCH ODDS")
    assert "⚽ Arsenal vs Chelsea — Arsenal" in text
    assert "🕒 20 Aug 2026, 19:45 UTC" in text
    assert "🔵 Back: Bet365 @ 2.50" in text
    assert "Stake: £50.00" in text
    assert "🔴 Lay: Betfair @ 2.60" in text
    assert "Lay stake: £48.08" in text
    assert "Liability: £76.93" in text
    assert "Liquidity: £200.00" in text
    assert "📱 Back: https://example.test/bookmaker" in text
    assert "📱 Lay: https://example.test/exchange" in text


def test_notify_deduplicates_atomically_during_cooldown(opportunity):
    sent = []
    release = threading.Event()

    def send(payload):
        sent.append(payload)
        release.wait(1)

    alerter = SignalAlerter(
        SignalConfig(sender="+441111", recipient="+442222", cooldown_seconds=900),
        send_func=send,
    )
    try:
        assert alerter.notify_bet(opportunity) is True
        assert alerter.notify_bet(dict(opportunity)) is False
        release.set()
        assert alerter.flush(timeout=1)
    finally:
        alerter.close()

    assert len(sent) == 1
    assert sent[0]["number"] == "+441111"
    assert sent[0]["recipients"] == ["+442222"]


def test_failed_send_is_retried_and_uses_strict_timeout(opportunity):
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        if len(attempts) == 1:
            return httpx.Response(503, request=request)
        return httpx.Response(
            200,
            request=request,
            json={"jsonrpc": "2.0", "result": 1, "id": "send"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    config = SignalConfig(
        api_url="http://127.0.0.1:8080",
        sender="+441111",
        recipient="+442222",
        request_timeout=3.0,
        max_attempts=3,
        retry_backoff=0,
    )
    alerter = SignalAlerter(config, client=client)
    try:
        assert alerter.notify_bet(opportunity)
        assert alerter.flush(timeout=1)
    finally:
        alerter.close()

    assert len(attempts) == 2
    assert attempts[0].url == httpx.URL("http://127.0.0.1:8080/api/v1/rpc")
    assert attempts[0].extensions["timeout"] == {
        "connect": 3.0,
        "read": 3.0,
        "write": 3.0,
        "pool": 3.0,
    }


def test_rpc_payload_wraps_group_send_parameters(opportunity):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            request=request,
            json={"jsonrpc": "2.0", "result": 1, "id": "send"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    alerter = SignalAlerter(
        SignalConfig(sender="+441111", group_id="group-id"), client=client
    )
    try:
        assert alerter.notify_bet(opportunity)
        assert alerter.flush(timeout=1)
    finally:
        alerter.close()

    body = __import__("json").loads(requests[0].content)
    assert body["method"] == "send"
    assert body["params"]["account"] == "+441111"
    assert body["params"]["groupId"] == "group-id"
    assert "recipient" not in body["params"]


def test_config_from_env_requires_phone_numbers(monkeypatch):
    monkeypatch.delenv("SIGNAL_GROUP_ID", raising=False)
    monkeypatch.delenv("SIGNAL_SENDER", raising=False)
    monkeypatch.delenv("SIGNAL_RECIPIENT", raising=False)
    monkeypatch.delenv("SIGNAL_RECIPIENT_NUMBER", raising=False)

    with pytest.raises(ValueError, match="SIGNAL_SENDER"):
        SignalConfig.from_env(env_file="/dev/null")


def test_group_target_uses_group_id_instead_of_recipients(opportunity):
    sent = []
    alerter = SignalAlerter(
        SignalConfig(sender="+441111", group_id="group-base64-id"),
        send_func=sent.append,
    )
    try:
        assert alerter.notify_bet(opportunity)
        assert alerter.flush(timeout=1)
    finally:
        alerter.close()

    assert sent[0]["groupId"] == "group-base64-id"
    assert "recipients" not in sent[0]


def test_group_id_takes_precedence_over_legacy_recipient(monkeypatch):
    monkeypatch.setenv("SIGNAL_SENDER", "+441111")
    monkeypatch.setenv("SIGNAL_GROUP_ID", "group-id")
    monkeypatch.setenv("SIGNAL_RECIPIENT", "+442222")

    config = SignalConfig.from_env(env_file="/dev/null")

    assert config.group_id == "group-id"
    assert config.target_kind == "group"


def test_legacy_signal_recipient_number_environment_name_is_supported(monkeypatch):
    monkeypatch.setenv("SIGNAL_SENDER", "+441111")
    monkeypatch.delenv("SIGNAL_GROUP_ID", raising=False)
    monkeypatch.delenv("SIGNAL_RECIPIENT", raising=False)
    monkeypatch.setenv("SIGNAL_RECIPIENT_NUMBER", "+443333")

    config = SignalConfig.from_env(env_file="/dev/null")

    assert config.recipient == "+443333"
    assert config.target_kind == "direct recipient"


def test_hermes_cli_uses_documented_send_command(monkeypatch, opportunity):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return type("Result", (), {"returncode": 0})()

    monkeypatch.setattr("signal_alerter.subprocess.run", fake_run)

    assert notify_via_hermes_cli(opportunity, group_id="group-id") is True
    command, kwargs = calls[0]
    assert command == ["hermes", "send", "--to", "signal:group:group-id", "--quiet"]
    assert kwargs["input"] == format_opportunity(opportunity)
    assert kwargs["timeout"] == 3.0
