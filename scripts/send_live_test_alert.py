#!/usr/bin/env python3
"""Send one real alert to the configured Signal group.

Run from the repository root:
    python scripts/send_live_test_alert.py

Set SIGNAL_GROUP_ID in .env. You can retrieve group IDs with signal-cli's
``listGroups`` command (for a container, run it inside that container), or inspect
Hermes-discovered Signal targets with ``hermes send --list signal``. Group IDs
are opaque strings: copy one exactly and do not commit the populated .env file.

If SIGNAL_GROUP_ID is empty, the script permits the legacy SIGNAL_RECIPIENT
fallback but prints a warning because Note to Self may not trigger a push alert.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from signal_alerter import SignalConfig, format_opportunity


def main() -> int:
    try:
        config = SignalConfig.from_env(str(PROJECT_ROOT / ".env"))
    except (ValueError, TypeError) as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        print("Set SIGNAL_API_URL, SIGNAL_SENDER and SIGNAL_GROUP_ID in .env.")
        return 2

    opportunity = {
        "event_name": "Arsenal vs Chelsea",
        "market": "Match Odds",
        "competition": "Premier League",
        "mode": "FREE_BET_SNR",
        "selection_name": "Draw",
        "rating_percentage": 79.29,
        "profit": 15.86,
        "start_time": datetime.now(timezone.utc) + timedelta(hours=2),
        "bookmaker": "Ladbrokes",
        "back_odds": 6.00,
        "stake": 20.00,
        "exchange": "Smarkets",
        "lay_odds": 6.20,
        "lay_stake": 16.18,
        "liability": 84.14,
        "available_liquidity": 350.00,
    }
    params: dict[str, object] = {
        "message": "LIVE GROUP TEST — no bet should be placed\n\n"
        + format_opportunity(opportunity),
        "account": config.sender,
    }
    if config.group_id:
        params["groupId"] = config.group_id
        print(f"Target: Signal group {config.group_id}")
    else:
        params["recipient"] = [config.recipient]
        print("WARNING: SIGNAL_GROUP_ID is unset; using direct-recipient fallback.")
        print(f"Target: {config.recipient}")

    payload = {
        "jsonrpc": "2.0",
        "method": "send",
        "params": params,
        "id": f"live_test_{int(time.time() * 1000)}",
    }
    print(f"POST {config.send_url}")
    started = time.perf_counter()
    try:
        response = httpx.post(
            config.send_url,
            json=payload,
            timeout=config.request_timeout,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(f"HTTP status: {response.status_code}")
        print(f"Response time: {elapsed_ms:.0f} ms")
        response.raise_for_status()
        body = response.json()
        if body.get("error"):
            print(f"FAILED: Signal RPC error: {body['error']}", file=sys.stderr)
            return 1
    except httpx.TimeoutException as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(f"FAILED after {elapsed_ms:.0f} ms: Signal API timed out: {exc}", file=sys.stderr)
        return 1
    except httpx.ConnectError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(
            f"FAILED after {elapsed_ms:.0f} ms: local Signal container did not respond: {exc}",
            file=sys.stderr,
        )
        return 1
    except httpx.HTTPStatusError as exc:
        body = exc.response.text.strip()
        print(f"FAILED: Signal API rejected the request: {body or exc}", file=sys.stderr)
        return 1
    except httpx.RequestError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(f"FAILED after {elapsed_ms:.0f} ms: network error: {exc}", file=sys.stderr)
        return 1

    print("SUCCESS: signal-cli accepted the group message.")
    if response.content:
        print("Response:", json.dumps(response.json(), ensure_ascii=False))
    print("Confirm receipt on a different recipient account to verify push notifications.")
    if config.sender == config.recipient or not config.recipient:
        print(
            "NOTE: Signal normally does not notify the phone for messages sent by "
            "another linked device of that same Signal account. Use a separate "
            "Signal bot account as SIGNAL_SENDER for an actual push alert."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
