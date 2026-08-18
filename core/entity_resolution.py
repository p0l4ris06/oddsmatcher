"""
Entity resolution: reconciles the same real-world fixture and the same
real-world selection across providers that name things differently
("Man Utd" vs "Manchester United", "Utd" vs "United", etc).

Name similarity alone is not a safe matching signal for sports fixtures —
reverse fixtures ("Arsenal vs Chelsea" / "Chelsea vs Arsenal") and repeat
meetings across a season both produce high string-similarity scores against
the wrong event. Every event match here is therefore gated on BOTH name
similarity AND kickoff-time proximity.
"""
from __future__ import annotations

import re
from datetime import timedelta

from rapidfuzz import fuzz

from core.models import Event, MatchedPair, Selection

_PUNCTUATION_RE = re.compile(r"[^\w\s]")
_WHITESPACE_RE = re.compile(r"\s+")

# Common naming variants that otherwise depress the fuzzy score below
# threshold. Deliberately conservative — this is a normalisation aid, not a
# team database.
_ALIASES = {
    "utd": "united",
    "man utd": "manchester united",
    "man city": "manchester city",
    "spurs": "tottenham hotspur",
    "wolves": "wolverhampton wanderers",
}


def normalize(name: str) -> str:
    n = name.lower().strip()
    n = _PUNCTUATION_RE.sub("", n)
    n = _WHITESPACE_RE.sub(" ", n)
    return _ALIASES.get(n, n)


def is_match(name_a: str, name_b: str, threshold: int = 80) -> bool:
    """True if the token sort ratio between two strings meets the threshold."""
    return fuzz.token_sort_ratio(normalize(name_a), normalize(name_b)) >= threshold


def name_score(name_a: str, name_b: str) -> float:
    return fuzz.token_sort_ratio(normalize(name_a), normalize(name_b))


def match_events(
    bookmaker_events: list[Event],
    exchange_events: list[Event],
    threshold: int = 80,
    max_time_delta_minutes: int = 180,
) -> list[MatchedPair]:
    """
    Pairs bookmaker events with exchange events for the same fixture.

    Each bookmaker event is matched to at most one exchange event: the
    highest-scoring exchange candidate that also falls inside the kickoff
    time window. This is a straightforward greedy match rather than a global
    optimum (e.g. Hungarian algorithm) — fine at the event volumes a single
    sport/day produces, and easy to reason about.

    Deliberately many-to-one on the exchange side: many different
    bookmakers' listings of "Arsenal vs Chelsea" should all be allowed to
    match the single Betfair/Smarkets market for that fixture — that's the
    normal case, not a collision to guard against. What must stay one-to-one
    is a single bookmaker event only ever picking one exchange event, which
    the per-bk_event best-candidate search below already guarantees.
    """
    max_delta = timedelta(minutes=max_time_delta_minutes)
    pairs: list[MatchedPair] = []

    for bk_event in bookmaker_events:
        best_candidate: Event | None = None
        best_score = 0.0

        for ex_event in exchange_events:
            if abs(bk_event.start_time - ex_event.start_time) > max_delta:
                continue

            score = name_score(bk_event.name, ex_event.name)
            if score > best_score:
                best_score = score
                best_candidate = ex_event

        if best_candidate is not None and best_score >= threshold:
            pairs.append(
                MatchedPair(
                    bookmaker_event=bk_event,
                    exchange_event=best_candidate,
                    confidence=best_score,
                )
            )

    return pairs


def match_selection(
    target: Selection,
    candidates: list[Selection],
    threshold: int = 80,
) -> Selection | None:
    """Finds the candidate selection (e.g. runner/outcome) that best matches target's name."""
    best: Selection | None = None
    best_score = 0.0
    for candidate in candidates:
        score = name_score(target.name, candidate.name)
        if score > best_score:
            best_score = score
            best = candidate
    if best is not None and best_score >= threshold:
        return best
    return None
