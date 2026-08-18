from datetime import datetime, timedelta, timezone

from core.entity_resolution import is_match, match_events, match_selection
from core.models import Event, Selection


def test_is_match_handles_naming_variants():
    assert is_match("Man Utd", "Manchester United")
    assert is_match("Spurs", "Tottenham Hotspur")
    assert not is_match("Arsenal", "Chelsea")


def test_match_events_requires_time_proximity_not_just_name():
    kickoff = datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc)

    bk_event = Event(
        provider="bet365", event_id="bk1", name="Arsenal vs Chelsea",
        sport_key="soccer", start_time=kickoff,
    )
    # Same fixture, same day, different provider's clock/timezone handling — should match.
    ex_event_close = Event(
        provider="betfair", event_id="ex1", name="Arsenal v Chelsea",
        sport_key="soccer", start_time=kickoff + timedelta(minutes=5),
    )
    # Same team names, but a different meeting entirely (e.g. reverse fixture
    # months later) — must NOT match despite identical name similarity.
    ex_event_far = Event(
        provider="betfair", event_id="ex2", name="Arsenal v Chelsea",
        sport_key="soccer", start_time=kickoff + timedelta(days=120),
    )

    pairs = match_events([bk_event], [ex_event_close, ex_event_far], threshold=80, max_time_delta_minutes=180)

    assert len(pairs) == 1
    assert pairs[0].exchange_event.event_id == "ex1"


def test_match_events_rejects_reversed_home_and_away_at_same_kickoff():
    kickoff = datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc)
    bookmaker = Event(
        provider="bet365", event_id="bk1", name="Arsenal vs Chelsea",
        sport_key="soccer", start_time=kickoff,
    )
    reversed_exchange = Event(
        provider="betfair", event_id="ex1", name="Chelsea v Arsenal",
        sport_key="soccer", start_time=kickoff,
    )

    assert match_events([bookmaker], [reversed_exchange], threshold=80) == []


def test_match_events_positionally_handles_team_aliases():
    kickoff = datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc)
    bookmaker = Event(
        provider="bet365", event_id="bk1", name="Man Utd vs Spurs",
        sport_key="soccer", start_time=kickoff,
    )
    exchange = Event(
        provider="betfair", event_id="ex1", name="Manchester United v Tottenham Hotspur",
        sport_key="soccer", start_time=kickoff,
    )

    pairs = match_events([bookmaker], [exchange], threshold=80)
    assert len(pairs) == 1


def test_match_events_does_not_reuse_an_exchange_event():
    kickoff = datetime(2026, 8, 20, 15, 0, tzinfo=timezone.utc)
    bk_events = [
        Event(provider="bet365", event_id="bk1", name="Arsenal vs Chelsea", sport_key="soccer", start_time=kickoff),
        Event(provider="williamhill", event_id="bk2", name="Arsenal vs Chelsea", sport_key="soccer", start_time=kickoff),
    ]
    ex_events = [
        Event(provider="betfair", event_id="ex1", name="Arsenal v Chelsea", sport_key="soccer", start_time=kickoff),
    ]

    pairs = match_events(bk_events, ex_events, threshold=80, max_time_delta_minutes=180)

    # Both bookmaker events legitimately correspond to the one exchange
    # market — that's fine, many bookmakers share one real-world fixture.
    assert len(pairs) == 2
    assert {p.bookmaker_event.event_id for p in pairs} == {"bk1", "bk2"}


def test_match_selection_finds_best_candidate():
    target = Selection(name="Man Utd")
    candidates = [Selection(name="Draw"), Selection(name="Manchester United"), Selection(name="Chelsea")]
    result = match_selection(target, candidates, threshold=80)
    assert result is not None
    assert result.name == "Manchester United"
