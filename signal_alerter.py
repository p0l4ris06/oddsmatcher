"""Non-blocking Signal alerts for matched-betting opportunities.

The module uses one daemon worker and a bounded queue, so HTTP requests never
run on the scraper thread. Call the module-level :func:`notify_bet` for simple
integration, or own a :class:`SignalAlerter` instance when lifecycle control is
important.
"""
from __future__ import annotations

import atexit
import hashlib
import logging
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Mapping, cast

import httpx
from dotenv import load_dotenv

from core.url_builder import generate_event_link

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SignalConfig:
    """Runtime configuration for the signal-cli-rest-api client."""

    api_url: str = "http://127.0.0.1:8080"
    sender: str = ""
    recipient: str = ""  # Legacy direct-message fallback.
    group_id: str = ""
    cooldown_seconds: float = 15 * 60
    request_timeout: float = 3.0
    max_attempts: int = 3
    retry_backoff: float = 0.5
    queue_size: int = 256

    def __post_init__(self) -> None:
        if not self.sender:
            raise ValueError("SIGNAL_SENDER is required")
        if not self.group_id and not self.recipient:
            raise ValueError("SIGNAL_GROUP_ID or SIGNAL_RECIPIENT is required")
        if not 0 < self.request_timeout <= 3:
            raise ValueError("request_timeout must be greater than 0 and at most 3 seconds")
        if self.cooldown_seconds < 0:
            raise ValueError("cooldown_seconds cannot be negative")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.retry_backoff < 0:
            raise ValueError("retry_backoff cannot be negative")
        if self.queue_size < 1:
            raise ValueError("queue_size must be at least 1")

    @classmethod
    def from_env(cls, env_file: str | None = None) -> "SignalConfig":
        """Load `.env`, then create configuration from SIGNAL_* variables."""
        load_dotenv(dotenv_path=env_file)
        return cls(
            api_url=os.getenv("SIGNAL_API_URL", "http://127.0.0.1:8080"),
            sender=os.getenv("SIGNAL_SENDER", "").strip(),
            group_id=os.getenv("SIGNAL_GROUP_ID", "").strip(),
            recipient=(
                os.getenv("SIGNAL_RECIPIENT", "").strip()
                or os.getenv("SIGNAL_RECIPIENT_NUMBER", "").strip()
            ),
            cooldown_seconds=float(os.getenv("SIGNAL_COOLDOWN_SECONDS", "900")),
            request_timeout=float(os.getenv("SIGNAL_REQUEST_TIMEOUT", "3")),
            max_attempts=int(os.getenv("SIGNAL_MAX_ATTEMPTS", "3")),
            retry_backoff=float(os.getenv("SIGNAL_RETRY_BACKOFF", "0.5")),
            queue_size=int(os.getenv("SIGNAL_QUEUE_SIZE", "256")),
        )

    @property
    def send_url(self) -> str:
        base = self.api_url.rstrip("/")
        return base if base.endswith("/api/v1/rpc") else f"{base}/api/v1/rpc"

    @property
    def target_kind(self) -> str:
        return "group" if self.group_id else "direct recipient"

    @property
    def target(self) -> str:
        return self.group_id or self.recipient


def _value(opportunity: Any, name: str, default: Any = None) -> Any:
    if isinstance(opportunity, Mapping):
        return opportunity.get(name, default)
    return getattr(opportunity, name, default)


def _label(value: Any) -> str:
    if isinstance(value, Enum):
        value = value.value
    return str(value).replace("_", " ").strip().upper()


def _money(value: Any) -> str:
    return "N/A" if value is None else f"£{float(value):,.2f}"


def _odds(value: Any) -> str:
    return "N/A" if value is None else f"{float(value):.2f}"


def _format_start_time(value: Any) -> str:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if isinstance(value, datetime):
        zone = value.tzname() or "local"
        return value.strftime(f"%d %b %Y, %H:%M {zone}")
    return "TBC"


def _first_present(source: Mapping[str, Any], *names: str) -> Any:
    """Return the first present key, preserving valid falsey values such as 0."""
    for name in names:
        if name in source:
            return source[name]
    return None


def adapt_engine_payload_to_alerter(engine_output: Mapping[str, Any]) -> dict[str, Any]:
    """Map common engine field names to the stable alerting schema.

    The source mapping is never changed. Extend the aliases here if a provider
    uses different names; keep provider-specific translation out of the sender.
    """
    aliases = {
        "event_name": ("event_name", "event", "fixture"),
        "market": ("market", "market_type"),
        "mode": ("mode", "bet_type"),
        "selection_name": ("selection_name", "selection", "outcome"),
        "rating_percentage": ("rating_percentage", "rating", "rating_pct"),
        "profit": ("profit", "expected_profit"),
        "start_time": ("start_time", "kickoff", "event_time"),
        "sport": ("sport", "sport_key"),
        "competition": ("competition", "league", "competition_name"),
        "bookmaker": ("bookmaker", "bookmaker_name"),
        "bookmaker_event_id": ("bookmaker_event_id", "bookmaker_fixture_id"),
        "back_odds": ("back_odds", "back_price"),
        "stake": ("stake", "back_stake"),
        "exchange": ("exchange", "exchange_name"),
        "exchange_event_id": ("exchange_event_id", "event_id"),
        "exchange_market_id": ("exchange_market_id", "market_id"),
        "lay_odds": ("lay_odds", "lay_price"),
        "lay_stake": ("lay_stake", "recommended_lay_stake"),
        "liability": ("liability", "lay_liability"),
        "available_liquidity": ("available_liquidity", "liquidity"),
        "bookmaker_url": ("bookmaker_url", "bookmaker_link", "back_url"),
        "exchange_url": ("exchange_url", "exchange_link", "lay_url"),
    }
    return {
        target: value
        for target, source_names in aliases.items()
        if (value := _first_present(engine_output, *source_names)) is not None
    }


def _is_free_bet_mode(value: Any) -> bool:
    if isinstance(value, Enum):
        value = value.value
    return str(value).strip().casefold() in {"free_bet_snr", "free bet snr"}


def _event_links(opportunity: Any) -> tuple[str | None, str | None]:
    event_name = str(_value(opportunity, "event_name", ""))
    sport = str(_value(opportunity, "sport", _value(opportunity, "sport_key", "football")))
    competition = _value(opportunity, "competition", _value(opportunity, "league"))
    start_time = _value(opportunity, "start_time")
    bookmaker_url = _value(opportunity, "bookmaker_url")
    exchange_url = _value(opportunity, "exchange_url")

    if not bookmaker_url:
        try:
            bookmaker_url = generate_event_link(
                str(_value(opportunity, "bookmaker", "")),
                event_name,
                sport,
                event_id=_value(opportunity, "bookmaker_event_id"),
                competition=competition,
                start_time=start_time,
            )
        except ValueError:
            logger.debug("Could not generate bookmaker event link", exc_info=True)
    if not exchange_url:
        try:
            exchange_url = generate_event_link(
                str(_value(opportunity, "exchange", "")),
                event_name,
                sport,
                event_id=_value(opportunity, "exchange_event_id"),
                market_id=_value(opportunity, "exchange_market_id", _value(opportunity, "market_id")),
                competition=competition,
                start_time=start_time,
            )
        except ValueError:
            logger.debug("Could not generate exchange event link", exc_info=True)
    return bookmaker_url, exchange_url


def _format_links(opportunity: Any) -> list[str]:
    bookmaker_url, exchange_url = _event_links(opportunity)
    lines: list[str] = []
    if bookmaker_url:
        lines.append(f"📱 Back: {bookmaker_url}")
    if exchange_url:
        lines.append(f"📱 Lay: {exchange_url}")
    return lines


def _format_free_bet(opportunity: Any) -> str:
    bookmaker = _value(opportunity, "bookmaker", "Bookmaker")
    exchange = _value(opportunity, "exchange", "Exchange")
    event = _value(opportunity, "event_name", "Unknown event")
    selection = _value(opportunity, "selection_name", "Unknown selection")
    retention = float(_value(opportunity, "rating_percentage", 0) or 0)
    profit = _value(opportunity, "profit")
    stake = _value(opportunity, "stake")
    back_odds = _value(opportunity, "back_odds")
    lay_odds = _value(opportunity, "lay_odds")
    lay_stake = _value(opportunity, "lay_stake")
    liability = _value(opportunity, "liability")
    liquidity = _value(opportunity, "available_liquidity")
    start_time = _format_start_time(_value(opportunity, "start_time"))

    lines = [
        f"🎁 FREE BET SNR — {bookmaker}",
        f"⚽ {event} — {selection}",
        f"🕒 {start_time}",
        "",
        f"📊 Retention: {retention:.1f}% | Profit: {_money(profit)} on {_money(stake)} FB",
        f"🔵 Back: {bookmaker} @ {_odds(back_odds)} (Use Free Bet)",
        f"🔴 Lay: {exchange} @ {_odds(lay_odds)} | Lay: {_money(lay_stake)}",
        f"🛡️ Liability: {_money(liability)} | Liquidity: {_money(liquidity)}",
    ]
    links = _format_links(opportunity)
    if links:
        lines.extend(["", *links])
    return "\n".join(lines)


def format_opportunity(opportunity: Any) -> str:
    """Render an opportunity as compact, plain text suitable for Signal (mobile-friendly)."""
    if _is_free_bet_mode(_value(opportunity, "mode", "")):
        return _format_free_bet(opportunity)

    mode = _label(_value(opportunity, "mode", "BET"))
    market = _label(_value(opportunity, "market", ""))
    rating = float(_value(opportunity, "rating_percentage", 0))
    event = _value(opportunity, "event_name", "Unknown event")
    selection = _value(opportunity, "selection_name", "Unknown selection")
    bookmaker = _value(opportunity, "bookmaker", "Bookmaker")
    exchange = _value(opportunity, "exchange", "Exchange")
    liquidity = _value(opportunity, "available_liquidity")
    profit = _value(opportunity, "profit")
    stake = _value(opportunity, "stake")
    back_odds = _value(opportunity, "back_odds")
    lay_odds = _value(opportunity, "lay_odds")
    lay_stake = _value(opportunity, "lay_stake")
    liability = _value(opportunity, "liability")
    start_time = _format_start_time(_value(opportunity, "start_time"))

    # Compact header for mobile
    header = f"🚨 MATCHED BET {mode} {rating:.1f}%"
    if market:
        header += f" {market}"

    lines = [
        header,
        f"⚽ {event} — {selection}",
        f"🕒 {start_time}",
        "",
        f"🔵 Back: {bookmaker} @ {_odds(back_odds)}",
        f"   Stake: {_money(stake)}",
        "",
        f"🔴 Lay: {exchange} @ {_odds(lay_odds)}",
        f"   Lay stake: {_money(lay_stake)} | Liability: {_money(liability)}",
        f"   Liquidity: {_money(liquidity)}",
    ]
    if profit is not None:
        lines.insert(3, f"💰 Profit: {_money(profit)}")

    links = _format_links(opportunity)
    if links:
        lines.extend(["", *links])

    return "\n".join(lines).rstrip()


class SignalAlerter:
    """Thread-safe, non-blocking Signal sender with TTL deduplication."""

    _STOP = object()

    def __init__(
        self,
        config: SignalConfig,
        *,
        client: httpx.Client | None = None,
        send_func: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self._client = client or httpx.Client()
        self._owns_client = client is None
        self._send_func = send_func or self._send_with_retries
        self._queue: queue.Queue[tuple[str, dict[str, Any]] | object] = queue.Queue(
            maxsize=config.queue_size
        )
        self._seen: dict[str, float] = {}
        self._seen_lock = threading.Lock()
        self._closed = False
        self._worker = threading.Thread(
            target=self._run,
            name="signal-alert-worker",
            daemon=True,
        )
        self._worker.start()

    def notify_bet(self, opportunity: Any) -> bool:
        """Queue an alert immediately; return False if duplicate/full/closed."""
        if self._closed:
            logger.warning("Signal alert ignored because the alerter is closed")
            return False

        key = self._dedup_key(opportunity)
        now = time.monotonic()
        with self._seen_lock:
            self._purge_expired(now)
            if key in self._seen:
                logger.debug("Suppressed duplicate Signal alert: %s", key)
                return False
            # Reserve before queueing so concurrent callers cannot race.
            self._seen[key] = now

        payload: dict[str, Any] = {
            "message": format_opportunity(opportunity),
            "number": self.config.sender,
        }
        if self.config.group_id:
            payload["groupId"] = self.config.group_id
        else:
            payload["recipients"] = [self.config.recipient]
        try:
            self._queue.put_nowait((key, payload))
        except queue.Full:
            with self._seen_lock:
                self._seen.pop(key, None)
            logger.error("Signal alert queue is full; alert was dropped")
            return False
        return True

    def _dedup_key(self, opportunity: Any) -> str:
        mode = _value(opportunity, "mode", "")
        market = _value(opportunity, "market", "")
        parts = (
            _value(opportunity, "event_name", ""),
            f"{mode}|{market}",
            _value(opportunity, "selection_name", ""),
            _value(opportunity, "bookmaker", ""),
        )
        canonical = "|\n".join(str(p).strip().casefold() for p in parts)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _purge_expired(self, now: float) -> None:
        cutoff = now - self.config.cooldown_seconds
        expired = [key for key, timestamp in self._seen.items() if timestamp <= cutoff]
        for key in expired:
            del self._seen[key]

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is self._STOP:
                    return
                queued = cast(tuple[str, dict[str, Any]], item)
                key, payload = queued
                try:
                    self._send_func(payload)
                except Exception:
                    # Failed alerts become eligible on the next scraper interval.
                    with self._seen_lock:
                        self._seen.pop(key, None)
                    logger.exception("Signal alert delivery failed after retries")
            finally:
                self._queue.task_done()

    def _send_with_retries(self, payload: dict[str, Any]) -> None:
        last_error: Exception | None = None
        params: dict[str, Any] = {
            "account": payload["number"],
            "message": payload["message"],
        }
        if "groupId" in payload:
            params["groupId"] = payload["groupId"]
        else:
            params["recipient"] = payload["recipients"]
        rpc_payload = {
            "jsonrpc": "2.0",
            "method": "send",
            "params": params,
            "id": f"send_{int(time.time() * 1000)}",
        }
        for attempt in range(1, self.config.max_attempts + 1):
            try:
                response = self._client.post(
                    self.config.send_url,
                    json=rpc_payload,
                    timeout=self.config.request_timeout,
                )
                response.raise_for_status()
                body = response.json()
                if body.get("error"):
                    raise RuntimeError(f"Signal RPC error: {body['error']}")
                logger.info("Signal alert delivered")
                return
            except (httpx.RequestError, httpx.HTTPStatusError, RuntimeError) as exc:
                last_error = exc
                retryable = (
                    not isinstance(exc, httpx.HTTPStatusError)
                    or exc.response.status_code == 429
                    or exc.response.status_code >= 500
                )
                if not retryable or attempt == self.config.max_attempts:
                    break
                delay = self.config.retry_backoff * (2 ** (attempt - 1))
                logger.warning(
                    "Signal send attempt %d/%d failed; retrying in %.2fs: %s",
                    attempt,
                    self.config.max_attempts,
                    delay,
                    exc,
                )
                if delay:
                    time.sleep(delay)
        assert last_error is not None
        raise last_error

    def flush(self, timeout: float | None = None) -> bool:
        """Wait for queued work, primarily for orderly shutdown and tests."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._queue.all_tasks_done.wait(remaining)
        return True

    def close(self, timeout: float = 3.0) -> None:
        """Best-effort drain, stop the worker, and close owned HTTP resources."""
        if self._closed:
            return
        self._closed = True
        self.flush(timeout=timeout)
        try:
            self._queue.put_nowait(self._STOP)
        except queue.Full:
            logger.warning("Could not enqueue Signal worker shutdown marker")
        self._worker.join(timeout=timeout)
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "SignalAlerter":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


_default_alerter: SignalAlerter | None = None
_default_lock = threading.Lock()


def notify_via_hermes_cli(
    bet_data: Mapping[str, Any],
    *,
    group_id: str | None = None,
    timeout: float = 3.0,
) -> bool:
    """Send through Hermes' documented ``hermes send`` command.

    The message is passed on stdin rather than interpolated into a shell command,
    avoiding quoting bugs and shell injection. This function is synchronous;
    call it from a worker if the scraper loop must remain non-blocking.
    """
    explicit_group = group_id or os.getenv("SIGNAL_GROUP_ID", "")
    target = explicit_group.strip()
    is_group = bool(target)
    if not target:
        target = (
            os.getenv("SIGNAL_RECIPIENT", "").strip()
            or os.getenv("SIGNAL_RECIPIENT_NUMBER", "").strip()
        )
    if not target:
        raise ValueError("SIGNAL_GROUP_ID or SIGNAL_RECIPIENT is required")
    target_ref = f"signal:group:{target}" if is_group else f"signal:{target}"

    try:
        result = subprocess.run(
            ["hermes", "send", "--to", target_ref, "--quiet"],
            input=format_opportunity(bet_data),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.exception("Hermes Signal delivery failed")
        return False
    if result.returncode != 0:
        logger.error(
            "Hermes Signal delivery failed with exit code %d: %s",
            result.returncode,
            result.stderr.strip(),
        )
        return False
    return True


def notify_bet(opportunity_dict: Mapping[str, Any]) -> bool:
    """Queue a bet using lazy configuration loaded from `.env`."""
    global _default_alerter
    if _default_alerter is None:
        with _default_lock:
            if _default_alerter is None:
                _default_alerter = SignalAlerter(SignalConfig.from_env())
                atexit.register(_default_alerter.close)
    return _default_alerter.notify_bet(opportunity_dict)