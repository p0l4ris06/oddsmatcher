"""
Central configuration, loaded from environment variables (see .env.example).

All external-service credentials live here and nowhere else, so the rest of
the codebase never touches raw secrets.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

from dotenv import load_dotenv

load_dotenv()


def _float_env(name: str, default: float) -> float:
    val = os.getenv(name)
    return float(val) if val else default


def _int_env(name: str, default: int) -> int:
    val = os.getenv(name)
    return int(val) if val else default


@dataclass
class BetfairSettings:
    app_key: Optional[str] = field(default_factory=lambda: os.getenv("BETFAIR_APP_KEY"))
    username: Optional[str] = field(default_factory=lambda: os.getenv("BETFAIR_USERNAME"))
    password: Optional[str] = field(default_factory=lambda: os.getenv("BETFAIR_PASSWORD"))
    cert_path: Optional[str] = field(default_factory=lambda: os.getenv("BETFAIR_CERT_PATH"))
    cert_key_path: Optional[str] = field(default_factory=lambda: os.getenv("BETFAIR_CERT_KEY_PATH"))

    @property
    def configured(self) -> bool:
        return bool(self.app_key and self.username and self.password)


@dataclass
class SmarketsSettings:
    username: Optional[str] = field(default_factory=lambda: os.getenv("SMARKETS_USERNAME"))
    password: Optional[str] = field(default_factory=lambda: os.getenv("SMARKETS_PASSWORD"))

    @property
    def configured(self) -> bool:
        return bool(self.username and self.password)


@dataclass
class OddsProviderSettings:
    provider: str = field(default_factory=lambda: os.getenv("ODDS_PROVIDER", "the_odds_api"))
    the_odds_api_key: Optional[str] = field(default_factory=lambda: os.getenv("THE_ODDS_API_KEY"))
    oddspapi_key: Optional[str] = field(default_factory=lambda: os.getenv("ODDSPAPI_KEY"))


@dataclass
class Settings:
    betfair: BetfairSettings = field(default_factory=BetfairSettings)
    smarkets: SmarketsSettings = field(default_factory=SmarketsSettings)
    odds: OddsProviderSettings = field(default_factory=OddsProviderSettings)
    default_commission: float = field(default_factory=lambda: _float_env("DEFAULT_COMMISSION", 0.05))
    fuzzy_match_threshold: int = field(default_factory=lambda: _int_env("FUZZY_MATCH_THRESHOLD", 80))
    max_event_time_delta_minutes: int = field(
        default_factory=lambda: _int_env("MAX_EVENT_TIME_DELTA_MINUTES", 180)
    )


settings = Settings()
