"""Translate The Odds API's identifiers into the names the rest of the app uses."""
from __future__ import annotations

import re

# The Odds API sport prefix -> generic sport name used by the exchange clients.
_SPORT_PREFIXES = {
    "soccer": "soccer",
    "tennis": "tennis",
    "golf": "golf",
    "cricket": "cricket",
    "boxing": "boxing",
    "rugbyunion": "rugby_union",
}


def exchange_sport(sport_key: str) -> str:
    """Map a league key such as ``soccer_epl`` to its sport, here ``soccer``.

    Unknown keys are returned unchanged, so generic names and raw exchange
    event-type IDs keep working.
    """
    prefix, separator, _ = sport_key.partition("_")
    return _SPORT_PREFIXES.get(prefix, sport_key) if separator else sport_key


def canonical_bookmaker(name: object) -> str:
    """Reduce a bookmaker name or API key to one comparable form.

    ``Ladbrokes``, ``ladbrokes`` and ``ladbrokes_uk`` all become ``ladbrokes``.
    Only the UK suffix is dropped: ``ladbrokes_au`` is a separate bookmaker.
    """
    lowered = re.sub(r"[_\s]+uk$", "", str(name).strip().casefold())
    return re.sub(r"[^a-z0-9]", "", lowered)
