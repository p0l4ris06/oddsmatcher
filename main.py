"""
FastAPI backend.

Run with:
    uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4

Example:
    GET /opportunities?sport=soccer&mode=qualifying&stake=50&commission=0.05

Startup/shutdown notes: the exchange and bookmaker clients are created and
(for the exchange) logged in ONCE at server startup via FastAPI's lifespan
hook, rather than on first request or per-request. Each holds a persistent
httpx.AsyncClient, so every request after startup reuses warm connections
instead of paying a new TLS handshake and a fresh Betfair login. Connections
are closed cleanly on shutdown.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, HTTPException, Query, Request

from core.bankroll_guard import BankrollPolicy
from core.bookmakers.odds_api import TheOddsAPIClient
from core.config import settings
from core.exchanges.betfair import BetfairClient
from core.matcher import find_opportunities
from core.models import OpportunityMode


@asynccontextmanager
async def lifespan(app: FastAPI):
    bookmaker = TheOddsAPIClient(api_key=settings.odds.the_odds_api_key) if settings.odds.the_odds_api_key else None

    exchange = None
    if settings.betfair.configured:
        exchange = BetfairClient(
            app_key=settings.betfair.app_key,
            username=settings.betfair.username,
            password=settings.betfair.password,
        )
        await exchange.login()

    app.state.bookmaker = bookmaker
    app.state.exchange = exchange
    try:
        yield
    finally:
        if bookmaker is not None:
            await bookmaker.aclose()
        if exchange is not None:
            await exchange.aclose()


app = FastAPI(title="Oddsmatcher API", version="0.1.0", lifespan=lifespan)


@app.get("/opportunities")
async def opportunities(
    request: Request,
    sport: str = Query("soccer", description="Sport key, e.g. 'soccer', 'tennis'"),
    mode: OpportunityMode = Query(OpportunityMode.QUALIFYING),
    stake: float = Query(50.0, gt=0),
    commission: float | None = Query(default=None),
    min_liquidity_only: bool = Query(False),
    # Bankroll guard parameters
    available_cash: float | None = Query(default=None, description="Available cash for back stakes"),
    exchange_balance: float | None = Query(default=None, description="Exchange cleared cash balance"),
    open_liability: float = Query(0.0, ge=0, description="Current open liability from other bets"),
    exchange_buffer: float = Query(0.0, ge=0, description="Safety margin on exchange balance"),
    max_open_liability: float | None = Query(default=None, ge=0, description="Hard cap on total open liability"),
    require_positive_profit: bool = Query(True, description="Reject opportunities with non-positive profit"),
):
    bookmaker = request.app.state.bookmaker
    exchange = request.app.state.exchange
    if bookmaker is None:
        raise HTTPException(status_code=503, detail="THE_ODDS_API_KEY is not set -- see .env.example")
    if exchange is None:
        raise HTTPException(status_code=503, detail="Betfair credentials are not fully set -- see .env.example")

    # Build bankroll policy if any parameters provided
    bankroll_policy = None
    if any(p is not None for p in [available_cash, exchange_balance, exchange_buffer, max_open_liability]):
        if available_cash is None or exchange_balance is None:
            raise HTTPException(
                status_code=400,
                detail="available_cash and exchange_balance are required when using bankroll guard",
            )
        bankroll_policy = BankrollPolicy(
            exchange_buffer=exchange_buffer,
            max_open_liability=max_open_liability,
            require_positive_profit=require_positive_profit,
        )

    results = await find_opportunities(
        bookmaker=bookmaker,
        exchange=exchange,
        sport_key=sport,
        mode=mode,
        stake=stake,
        commission=commission if commission is not None else settings.default_commission,
        fuzzy_threshold=settings.fuzzy_match_threshold,
        max_time_delta_minutes=settings.max_event_time_delta_minutes,
        min_liquidity_only=min_liquidity_only,
        bankroll_policy=bankroll_policy,
        available_cash=available_cash,
        exchange_balance=exchange_balance,
        open_liability=open_liability,
    )
    return [asdict(o) for o in results]


@app.get("/healthz")
def healthz():
    return {"status": "ok"}