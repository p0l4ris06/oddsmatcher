from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from core.url_builder import generate_event_link, slugify_event_name
from signal_alerter import format_opportunity


def test_slugify_event_name_normalizes_spacing_punctuation_and_accents():
    assert slugify_event_name("  Arsenal v Chelsea!  ") == "arsenal-v-chelsea"
    assert slugify_event_name("Paris Saint-Germain vs Olympique Lyonnais") == (
        "paris-saint-germain-vs-olympique-lyonnais"
    )
    assert slugify_event_name("Atlético Madrid v Málaga") == "atletico-madrid-v-malaga"


def test_smarkets_constructs_dated_competition_event_url():
    assert generate_event_link(
        "Smarkets",
        "Arsenal vs Chelsea",
        competition="Premier League",
        start_time=datetime(2026, 8, 20, 19, 45, tzinfo=timezone.utc),
    ) == (
        "https://smarkets.com/listing/sport/football/premier-league/"
        "2026/08/20/arsenal-vs-chelsea"
    )


def test_smarkets_uses_encoded_search_when_metadata_is_incomplete():
    link = generate_event_link("Smarkets", "Arsenal vs Chelsea")
    assert link.startswith("https://smarkets.com/search?")
    assert parse_qs(urlparse(link).query) == {"query": ["Arsenal vs Chelsea"]}


def test_ladbrokes_uses_event_id_and_falls_back_to_football_matches():
    assert generate_event_link(
        "Ladbrokes", "Arsenal vs Chelsea", event_id="123456789"
    ) == "https://sports.ladbrokes.com/event/football/123456789"
    assert generate_event_link("Ladbrokes", "Arsenal vs Chelsea") == (
        "https://sports.ladbrokes.com/sport/football/matches"
    )


def test_coral_and_bet365_use_event_ids_or_sport_fallbacks():
    assert generate_event_link("Coral", "Arsenal vs Chelsea", event_id="987") == (
        "https://sports.coral.co.uk/event/football/987"
    )
    assert generate_event_link("Coral", "Arsenal vs Chelsea") == (
        "https://sports.coral.co.uk/sport/football/matches"
    )
    assert generate_event_link("Bet365", "Arsenal vs Chelsea", event_id="FI123") == (
        "https://www.bet365.com/#/AC/B1/C1/D13/E123/FI123/"
    )
    assert generate_event_link("Bet365", "Arsenal vs Chelsea") == (
        "https://www.bet365.com/#/AC/B1/C1/D13/E0/F2/"
    )


def test_skybet_uses_event_id_or_football_competition_fallback():
    assert generate_event_link(
        "SkyBet",
        "Arsenal vs Chelsea",
        event_id="abc-123",
        competition="Premier League",
    ) == "https://www.skybet.com/football/premier-league/event/abc-123"
    assert generate_event_link(
        "SkyBet", "Arsenal vs Chelsea", competition="Premier League"
    ) == "https://www.skybet.com/football/premier-league"


def test_bookmaker_fallback_uses_specific_competition_directory():
    assert generate_event_link(
        "Ladbrokes", "Arsenal vs Chelsea", competition="Premier League"
    ) == "https://sports.ladbrokes.com/sport/football/premier-league"
    assert generate_event_link(
        "Coral", "Arsenal vs Chelsea", competition="Premier League"
    ) == "https://sports.coral.co.uk/sport/football/premier-league"


def test_betfair_prefers_exact_market_then_event_slug():
    assert generate_event_link(
        "Betfair", "Arsenal vs Chelsea", market_id="1.23456789"
    ) == "https://www.betfair.com/exchange/plus/football/market/1.23456789"
    assert generate_event_link(
        "Betfair", "Arsenal vs Chelsea", event_id="3456789"
    ) == (
        "https://www.betfair.com/exchange/plus/football/event/"
        "arsenal-vs-chelsea-3456789"
    )


def test_unknown_provider_raises_instead_of_guessing():
    with pytest.raises(ValueError, match="Unsupported provider"):
        generate_event_link("UnknownBookie", "Arsenal vs Chelsea")


def test_signal_formatter_generates_links_when_urls_are_missing():
    message = format_opportunity(
        {
            "event_name": "Arsenal vs Chelsea",
            "selection_name": "Draw",
            "market": "Match Odds",
            "mode": "FREE_BET_SNR",
            "bookmaker": "Ladbrokes",
            "bookmaker_event_id": "123456789",
            "exchange": "Smarkets",
            "back_odds": 6,
            "lay_odds": 6.2,
            "stake": 20,
            "lay_stake": 16.18,
            "liability": 84.14,
            "available_liquidity": 350,
            "rating_percentage": 79.29,
            "profit": 15.86,
        }
    )

    assert "https://sports.ladbrokes.com/event/football/123456789" in message
    assert "https://smarkets.com/search?query=Arsenal+vs+Chelsea" in message
    assert "📱 Back: https://sports.ladbrokes.com/event/football/123456789" in message
    assert "📱 Lay: https://smarkets.com/search?query=Arsenal+vs+Chelsea" in message


def test_explicit_urls_take_precedence_over_generated_links():
    message = format_opportunity(
        {
            "event_name": "Arsenal vs Chelsea",
            "selection_name": "Draw",
            "mode": "FREE_BET_SNR",
            "bookmaker": "Ladbrokes",
            "exchange": "Smarkets",
            "back_odds": 6,
            "lay_odds": 6.2,
            "stake": 20,
            "lay_stake": 16.18,
            "liability": 84.14,
            "available_liquidity": 350,
            "rating_percentage": 79.29,
            "profit": 15.86,
            "bookmaker_url": "https://tracking.example/bookie-event",
            "exchange_url": "https://tracking.example/exchange-event",
        }
    )
    # Explicit URLs should appear with emoji prefixes
    assert "📱 Back: https://tracking.example/bookie-event" in message
    assert "📱 Lay: https://tracking.example/exchange-event" in message
    # And they should be at the end of the message
    assert message.endswith(
        "📱 Back: https://tracking.example/bookie-event\n"
        "📱 Lay: https://tracking.example/exchange-event"
    )
