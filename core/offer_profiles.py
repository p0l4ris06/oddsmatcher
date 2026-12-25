"""Configurable bookmaker offer profiles and opportunity filtering."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from core.names import canonical_bookmaker


FREE_BET_SNR = "FREE_BET_SNR"
QUALIFYING_BET = "QUALIFYING_BET"
_PROFILE_TYPES = {FREE_BET_SNR, QUALIFYING_BET}


@dataclass(frozen=True)
class SNRResult:
    lay_stake: float
    guaranteed_profit: float
    retention_percentage: float
    liability: float


def calculate_snr(
    free_bet_stake: float,
    back_odds: float,
    lay_odds: float,
    exchange_commission: float = 0.0,
) -> SNRResult:
    """Calculate an SNR free bet using the requested equal-profit formulas."""
    if free_bet_stake <= 0:
        raise ValueError("free_bet_stake must be positive")
    if back_odds <= 1:
        raise ValueError("back_odds must be greater than 1")
    if lay_odds <= 1:
        raise ValueError("lay_odds must be greater than 1")
    if not 0 <= exchange_commission < 1:
        raise ValueError("exchange_commission must be between 0 (inclusive) and 1")
    denominator = lay_odds - exchange_commission
    if denominator <= 0:
        raise ValueError("lay_odds - exchange_commission must be positive")

    lay_stake = free_bet_stake * (back_odds - 1) / denominator
    guaranteed_profit = lay_stake * (1 - exchange_commission)
    retention = guaranteed_profit / free_bet_stake * 100
    liability = lay_stake * (lay_odds - 1)
    return SNRResult(lay_stake, guaranteed_profit, retention, liability)


@dataclass(frozen=True)
class AlertProfile:
    name: str
    type: str
    target_bookmakers: tuple[str, ...] = ("ALL",)
    enabled: bool = True
    stake: float | None = None
    min_back_odds: float | None = None
    max_back_odds: float | None = None
    min_retention_percentage: float | None = None
    min_rating_percentage: float | None = None
    min_exchange_liquidity: float = 0.0
    require_liability_coverage: bool = False
    exchange_commission: float = 0.0

    def __post_init__(self) -> None:
        normalized_type = _normalize_type(self.type)
        object.__setattr__(self, "type", normalized_type)
        object.__setattr__(
            self,
            "target_bookmakers",
            tuple(str(name).strip() for name in self.target_bookmakers),
        )
        if not self.name.strip():
            raise ValueError("profile name is required")
        if not self.target_bookmakers:
            raise ValueError("target_bookmakers cannot be empty")
        if self.min_back_odds is not None and self.min_back_odds <= 1:
            raise ValueError("min_back_odds must be greater than 1")
        if self.max_back_odds is not None and self.max_back_odds <= 1:
            raise ValueError("max_back_odds must be greater than 1")
        if (
            self.min_back_odds is not None
            and self.max_back_odds is not None
            and self.min_back_odds > self.max_back_odds
        ):
            raise ValueError("min_back_odds cannot exceed max_back_odds")
        if self.min_exchange_liquidity < 0:
            raise ValueError("min_exchange_liquidity cannot be negative")
        if not 0 <= self.exchange_commission < 1:
            raise ValueError("exchange_commission must be between 0 and 1")
        if self.type == FREE_BET_SNR:
            stake = self.stake
            retention = self.min_retention_percentage
            if stake is None or stake <= 0:
                raise ValueError("FREE_BET_SNR profiles require a positive stake")
            if retention is None:
                raise ValueError("FREE_BET_SNR profiles require min_retention_percentage")
        elif self.min_rating_percentage is None:
            raise ValueError("QUALIFYING_BET profiles require min_rating_percentage")

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "AlertProfile":
        data = dict(raw)
        data["target_bookmakers"] = tuple(data.get("target_bookmakers", ("ALL",)))
        return cls(**data)


def _normalize_type(value: Any) -> str:
    if isinstance(value, Enum):
        value = value.value
    normalized = str(value).strip().upper()
    aliases = {"FREE_BET_SNR": FREE_BET_SNR, "FREE BET SNR": FREE_BET_SNR,
               "QUALIFYING": QUALIFYING_BET, "QUALIFYING_BET": QUALIFYING_BET}
    try:
        return aliases[normalized]
    except KeyError as exc:
        raise ValueError(f"unsupported profile type: {value!r}") from exc


def load_profiles(path: str | Path = "promo_profiles.json") -> list[AlertProfile]:
    """Load and validate enabled and disabled profiles from JSON."""
    with Path(path).open(encoding="utf-8") as handle:
        document = json.load(handle)
    raw_profiles = document.get("profiles") if isinstance(document, dict) else document
    if not isinstance(raw_profiles, list):
        raise ValueError("profile config must contain a 'profiles' list")
    return [AlertProfile.from_dict(item) for item in raw_profiles]


def _mapping(item: Any) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return dict(item)
    if is_dataclass(item) and not isinstance(item, type):
        return asdict(item)
    raise TypeError("opportunity must be a mapping or dataclass instance")


def _bookmaker_matches(profile: AlertProfile, bookmaker: Any) -> bool:
    targets = {canonical_bookmaker(name) for name in profile.target_bookmakers}
    return "all" in targets or canonical_bookmaker(bookmaker) in targets


def _enrich(candidate: Mapping[str, Any], profile: AlertProfile) -> dict[str, Any] | None:
    output = dict(candidate)
    try:
        back_odds = float(output["back_odds"])
        liquidity_raw = output.get("available_liquidity")
        liquidity = None if liquidity_raw is None else float(liquidity_raw)
    except (KeyError, TypeError, ValueError):
        return None

    if not _bookmaker_matches(profile, output.get("bookmaker")):
        return None
    if profile.min_back_odds is not None and back_odds < profile.min_back_odds:
        return None
    if profile.max_back_odds is not None and back_odds > profile.max_back_odds:
        return None
    if liquidity is None or liquidity < profile.min_exchange_liquidity:
        return None

    if profile.type == FREE_BET_SNR:
        stake = profile.stake
        minimum_retention = profile.min_retention_percentage
        assert stake is not None and minimum_retention is not None
        try:
            result = calculate_snr(
                free_bet_stake=stake,
                back_odds=back_odds,
                lay_odds=float(output["lay_odds"]),
                exchange_commission=profile.exchange_commission,
            )
        except (KeyError, TypeError, ValueError):
            return None
        if result.retention_percentage < minimum_retention:
            return None
        if profile.require_liability_coverage and liquidity < result.liability:
            return None
        output.update(
            mode=FREE_BET_SNR,
            stake=stake,
            lay_stake=result.lay_stake,
            liability=result.liability,
            profit=result.guaranteed_profit,
            rating_percentage=result.retention_percentage,
            commission=profile.exchange_commission,
            liquidity_sufficient=liquidity >= result.lay_stake,
        )
    else:
        minimum_rating = profile.min_rating_percentage
        assert minimum_rating is not None
        try:
            rating = float(output["rating_percentage"])
            lay_stake = float(output["lay_stake"])
            liability = float(output["liability"])
        except (KeyError, TypeError, ValueError):
            return None
        if rating < minimum_rating:
            return None
        if profile.require_liability_coverage and liquidity < liability:
            return None
        if liquidity < lay_stake:
            return None
        output["mode"] = QUALIFYING_BET

    output["profile_name"] = profile.name
    return output


def filter_opportunities(
    market_feed: Iterable[Mapping[str, Any] | Any],
    profiles: Iterable[AlertProfile],
) -> list[dict[str, Any]]:
    """Return one enriched result per matching candidate/profile combination."""
    active_profiles = [profile for profile in profiles if profile.enabled]
    matches: list[dict[str, Any]] = []
    for raw_candidate in market_feed:
        candidate = _mapping(raw_candidate)
        for profile in active_profiles:
            matched = _enrich(candidate, profile)
            if matched is not None:
                matches.append(matched)
    return matches


def process_market_feed(
    market_feed: Iterable[Mapping[str, Any] | Any],
    profiles: Iterable[AlertProfile],
    *,
    notify: Callable[[dict[str, Any]], Any],
) -> list[dict[str, Any]]:
    """Filter a feed, call ``notify`` only for matches, and return those matches."""
    matches = filter_opportunities(market_feed, profiles)
    for opportunity in matches:
        notify(opportunity)
    return matches
