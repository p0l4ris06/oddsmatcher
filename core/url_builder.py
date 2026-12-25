"""Provider-aware mobile links for fast manual bet placement.

Prefer exact URLs supplied by an odds provider. This module derives a direct
route only when the provider exposes a stable pattern; otherwise it returns a
competition/sport listing or event-search URL rather than inventing a match URL.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from urllib.parse import quote, urlencode

from core.names import canonical_bookmaker

SPORT_ALIASES = {
    "soccer": "football",
    "association football": "football",
}

BOOKMAKER_EVENT_TEMPLATES = {
    "ladbrokes": "https://sports.ladbrokes.com/event/{sport}/{event_id}",
    "coral": "https://sports.coral.co.uk/event/{sport}/{event_id}",
    "bet365": "https://www.bet365.com/#/AC/B1/C1/D13/E123/{event_id}/",
    "skybet": "https://www.skybet.com/{sport}/{competition}/event/{event_id}",
}

SPORT_FALLBACKS = {
    "ladbrokes": "https://sports.ladbrokes.com/sport/{sport}/matches",
    "coral": "https://sports.coral.co.uk/sport/{sport}/matches",
    "bet365": "https://www.bet365.com/#/AC/B1/C1/D13/E0/F2/",
    "skybet": "https://www.skybet.com/{sport}",
    "betfair": "https://www.betfair.com/exchange/plus/{sport}",
}

COMPETITION_FALLBACKS = {
    "ladbrokes": "https://sports.ladbrokes.com/sport/{sport}/{competition}",
    "coral": "https://sports.coral.co.uk/sport/{sport}/{competition}",
    "skybet": "https://www.skybet.com/{sport}/{competition}",
    "betfair": "https://www.betfair.com/exchange/plus/{sport}/{competition}",
}


def slugify_event_name(event_name: str) -> str:
    """Convert text to a lowercase, URL-safe ASCII slug."""
    normalized = unicodedata.normalize("NFKD", event_name)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.casefold()).strip("-")
    if not slug:
        raise ValueError("event_name must contain at least one letter or number")
    return slug


def _normalize_sport(sport: str) -> str:
    normalized = sport.strip().casefold()
    normalized = SPORT_ALIASES.get(normalized, normalized)
    if not normalized:
        raise ValueError("sport is required")
    return slugify_event_name(normalized)


def _date_path(start_time: datetime | date | str | None) -> str | None:
    if isinstance(start_time, str):
        try:
            start_time = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(start_time, (date, datetime)):
        return None
    return start_time.strftime("%Y/%m/%d")


def generate_event_link(
    bookie_name: str,
    event_name: str,
    sport: str = "football",
    *,
    event_id: str | int | None = None,
    market_id: str | int | None = None,
    competition: str | None = None,
    start_time: datetime | date | str | None = None,
) -> str:
    """Build the most specific safe mobile web link available.

    Smarkets needs competition and event date for its complete slug route;
    otherwise its encoded search is safer than a fabricated listing URL.
    Bookmaker exact links require provider event IDs. Betfair prefers a market
    ID, then an event ID, and otherwise falls back to the competition/sport.
    """
    provider = canonical_bookmaker(bookie_name)
    normalized_sport = _normalize_sport(sport)
    event_slug = slugify_event_name(event_name)
    competition_slug = slugify_event_name(competition) if competition else None
    safe_event_id = quote(str(event_id).strip(), safe="") if event_id else None
    safe_market_id = quote(str(market_id).strip(), safe=".") if market_id else None

    if provider == "smarkets":
        date_path = _date_path(start_time)
        if competition_slug and date_path:
            return (
                f"https://smarkets.com/listing/sport/{normalized_sport}/"
                f"{competition_slug}/{date_path}/{event_slug}"
            )
        return "https://smarkets.com/search?" + urlencode({"query": event_name})

    if provider == "betfair":
        base = f"https://www.betfair.com/exchange/plus/{normalized_sport}"
        if safe_market_id:
            return f"{base}/market/{safe_market_id}"
        if safe_event_id:
            return f"{base}/event/{event_slug}-{safe_event_id}"
        if competition_slug:
            return COMPETITION_FALLBACKS[provider].format(
                sport=normalized_sport, competition=competition_slug
            )
        return SPORT_FALLBACKS[provider].format(sport=normalized_sport)

    if provider not in BOOKMAKER_EVENT_TEMPLATES:
        raise ValueError(f"Unsupported provider: {bookie_name}")

    if safe_event_id:
        return BOOKMAKER_EVENT_TEMPLATES[provider].format(
            sport=normalized_sport,
            competition=competition_slug or "matches",
            event_id=safe_event_id,
        )
    if competition_slug and provider in COMPETITION_FALLBACKS:
        return COMPETITION_FALLBACKS[provider].format(
            sport=normalized_sport, competition=competition_slug
        )
    return SPORT_FALLBACKS[provider].format(sport=normalized_sport)
