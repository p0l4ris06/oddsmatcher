"""Orchestration layer: fetch odds from a bookmaker provider and an exchange
client, resolve which events/selections correspond to each other, run them
through the math engine, and return ranked opportunities.

The bookmaker fetch and the exchange fetch don't depend on each other, so
they run concurrently via asyncio.gather rather than back-to-back -- wall
clock time is roughly max(bookmaker_latency, exchange_latency) instead of
their sum. The two exchange calls (list_events then get_market_odds) stay
sequential since the second genuinely needs the first's market IDs."""
from __future__ import annotations

import asyncio

from core.bankroll_guard import BankrollDecision, BankrollPolicy, assess_opportunity
from core.bookmakers.base import BookmakerOddsProvider
from core.entity_resolution import match_events, match_selection
from core.exchanges.base import ExchangeClient
from core.math_engine import (
    check_liquidity,
    free_bet_snr_lay_stake,
    free_bet_snr_rating_percentage,
    lay_liability,
    qualifying_lay_stake,
    qualifying_rating_percentage,
)
from core.models import Event, Opportunity, OpportunityMode


async def _fetch_exchange_odds(exchange: ExchangeClient, sport_key: str) -> list[Event]:
    events = await exchange.list_events(sport_key)
    return await exchange.get_market_odds(events)


async def find_opportunities(
    bookmaker: BookmakerOddsProvider,
    exchange: ExchangeClient,
    sport_key: str,
    mode: OpportunityMode = OpportunityMode.QUALIFYING,
    stake: float = 50.0,
    commission: float = 0.05,
    fuzzy_threshold: int = 80,
    max_time_delta_minutes: int = 180,
    min_liquidity_only: bool = False,
    bankroll_policy: BankrollPolicy | None = None,
    available_cash: float | None = None,
    exchange_balance: float | None = None,
    open_liability: float = 0.0,
) -> list[Opportunity]:
    bookmaker_events, exchange_events = await asyncio.gather(
        bookmaker.get_odds(sport_key),
        _fetch_exchange_odds(exchange, sport_key),
    )

    pairs = match_events(
        bookmaker_events,
        exchange_events,
        threshold=fuzzy_threshold,
        max_time_delta_minutes=max_time_delta_minutes,
    )

    opportunities: list[Opportunity] = []

    for pair in pairs:
        for bk_selection in pair.bookmaker_event.selections:
            if bk_selection.back_odds is None:
                continue

            ex_selection = match_selection(
                bk_selection, pair.exchange_event.selections, threshold=fuzzy_threshold
            )
            if ex_selection is None or ex_selection.lay_odds is None:
                continue

            back_odds = bk_selection.back_odds
            lay_odds = ex_selection.lay_odds

            if mode == OpportunityMode.QUALIFYING:
                lay_stake = qualifying_lay_stake(stake, back_odds, lay_odds, commission)
                rating = qualifying_rating_percentage(back_odds, lay_odds, commission)
            else:
                lay_stake = free_bet_snr_lay_stake(stake, back_odds, lay_odds, commission)
                rating = free_bet_snr_rating_percentage(back_odds, lay_odds, commission)

            liquidity_ok = check_liquidity(lay_stake, ex_selection.available_to_lay)
            if min_liquidity_only and not liquidity_ok:
                continue

            opportunity = Opportunity(
                event_name=pair.bookmaker_event.name,
                selection_name=bk_selection.name,
                mode=mode,
                bookmaker=pair.bookmaker_event.provider,
                exchange=exchange.name,
                back_odds=back_odds,
                lay_odds=lay_odds,
                stake=stake,
                lay_stake=round(lay_stake, 2),
                liability=round(lay_liability(lay_stake, lay_odds), 2),
                rating_percentage=round(rating, 3),
                commission=commission,
                available_liquidity=ex_selection.available_to_lay,
                liquidity_sufficient=liquidity_ok,
                match_confidence=round(pair.confidence, 1),
                start_time=pair.bookmaker_event.start_time,
            )

            # Apply bankroll guard if configured
            if bankroll_policy is not None and available_cash is not None and exchange_balance is not None:
                decision = assess_opportunity(
                    {
                        "stake": opportunity.stake,
                        "liability": opportunity.liability,
                        "profit": opportunity.liability * (
                            opportunity.rating_percentage / 100 - 1
                        )
                        if opportunity.mode == OpportunityMode.QUALIFYING
                        else opportunity.stake * opportunity.rating_percentage / 100,
                    },
                    available_cash=available_cash,
                    exchange_balance=exchange_balance,
                    open_liability=open_liability,
                    policy=bankroll_policy,
                )
                if not decision.approved:
                    continue

            opportunities.append(opportunity)

    return sorted(opportunities, key=lambda o: o.rating_percentage, reverse=True)