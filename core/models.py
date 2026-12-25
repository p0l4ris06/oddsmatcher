"""
Shared data models. Bookmaker and exchange clients both normalise their raw
API responses into these shapes before anything touches the entity resolver
or the math engine — that boundary is what keeps the rest of the codebase
provider-agnostic.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Side(str, Enum):
    BACK = "back"
    LAY = "lay"


@dataclass
class Selection:
    """A single outcome (e.g. a team, or 'Draw') within a market."""
    name: str
    back_odds: Optional[float] = None
    lay_odds: Optional[float] = None
    available_to_back: Optional[float] = None  # liquidity, in stake currency
    available_to_lay: Optional[float] = None
    source_id: Optional[str] = None  # provider-specific selection/runner id


@dataclass
class Event:
    """A single fixture/match as reported by one provider."""
    provider: str
    event_id: str
    name: str
    sport_key: str
    start_time: datetime
    selections: list[Selection] = field(default_factory=list)
    market_id: Optional[str] = None  # exchange-side market id, if applicable


@dataclass
class MatchedPair:
    """Two providers' views of what the entity resolver believes is the same fixture."""
    bookmaker_event: Event
    exchange_event: Event
    confidence: float  # 0-100 fuzzy match score used to pair them


class OpportunityMode(str, Enum):
    QUALIFYING = "qualifying"
    FREE_BET_SNR = "free_bet_snr"


@dataclass
class Opportunity:
    event_name: str
    selection_name: str
    mode: OpportunityMode
    bookmaker: str
    exchange: str
    back_odds: float
    lay_odds: float
    stake: float  # back_stake (qualifying) or free_bet_stake (SNR)
    lay_stake: float
    liability: float  # lay_stake * (lay_odds - 1)
    rating_percentage: float
    commission: float
    available_liquidity: Optional[float]
    liquidity_sufficient: bool
    match_confidence: float
    start_time: datetime
    profit: Optional[float] = None  # equalised result in GBP; negative = qualifying loss
