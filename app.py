"""
Streamlit dashboard.

Run with:
    streamlit run app.py

Binds to http://localhost:8501 by default.

Async note: Streamlit reruns the whole script on every interaction, with no
persistent event loop across reruns. Trying to cache a long-lived
httpx.AsyncClient across separate asyncio.run() calls (each spinning up its
own event loop) is a known source of "attached to a different loop" bugs.
So unlike main.py (one persistent event loop for the server's whole
lifetime, where a cached, logged-in client is safe and worth it), this
dashboard creates its clients, logs in, fetches, and closes -- all inside a
single asyncio.run() call per button click. You pay a fresh Betfair login
per click; for an interactive dashboard clicked occasionally, that's a
reasonable trade for not shipping a subtle cross-event-loop bug.
"""
from __future__ import annotations

import asyncio

import pandas as pd
import streamlit as st

from core.bankroll_guard import BankrollPolicy
from core.bookmakers.odds_api import TheOddsAPIClient
from core.config import settings
from core.exchanges.betfair import BetfairClient
from core.matcher import find_opportunities
from core.models import Opportunity, OpportunityMode

st.set_page_config(page_title="Oddsmatcher", layout="wide")
st.title("Oddsmatcher")
st.caption("Betfair Exchange × The Odds API — matched betting & arbitrage rating dashboard")

with st.sidebar:
    st.header("Settings")
    sport = st.selectbox(
        "Sport",
        options=["soccer", "tennis", "golf", "cricket", "rugby_union", "horse_racing"],
        index=0,
    )
    mode_label = st.radio("Mode", options=["Qualifying bet", "Free bet (SNR)"])
    mode = OpportunityMode.QUALIFYING if mode_label == "Qualifying bet" else OpportunityMode.FREE_BET_SNR
    stake = st.number_input(
        "Stake (£)" if mode == OpportunityMode.QUALIFYING else "Free bet stake (£)",
        min_value=1.0,
        value=50.0,
        step=5.0,
    )
    commission = st.slider("Exchange commission (%)", 0.0, 10.0, settings.default_commission * 100, 0.5) / 100
    threshold = st.slider("Fuzzy match threshold", 50, 100, settings.fuzzy_match_threshold, 1)
    min_liquidity_only = st.checkbox("Hide opportunities with insufficient liquidity", value=True)
    
    st.divider()
    st.header("Bankroll Guard (optional)")
    use_bankroll_guard = st.checkbox("Enable bankroll guard", value=False)
    
    available_cash = None
    exchange_balance = None
    open_liability = 0.0
    bankroll_policy = None
    
    if use_bankroll_guard:
        available_cash = st.number_input(
            "Available cash (£)",
            min_value=0.0,
            value=100.0,
            step=10.0,
            help="Cash available for back stakes (exclude overdraft/credit)",
        )
        exchange_balance = st.number_input(
            "Exchange balance (£)",
            min_value=0.0,
            value=200.0,
            step=10.0,
            help="Cleared cash at the exchange for liability coverage",
        )
        open_liability = st.number_input(
            "Current open liability (£)",
            min_value=0.0,
            value=0.0,
            step=10.0,
            help="Already-committed lay liability from open bets",
        )
        exchange_buffer = st.number_input(
            "Exchange buffer (£)",
            min_value=0.0,
            value=20.0,
            step=5.0,
            help="Safety margin kept on top of liability at exchange",
        )
        max_open_liability = st.number_input(
            "Max total open liability (£)",
            min_value=0.0,
            value=150.0,
            step=10.0,
            help="Hard cap on combined open liability (0 = no limit)",
        )
        require_positive_profit = st.checkbox("Require positive profit", value=True)
        
        bankroll_policy = BankrollPolicy(
            exchange_buffer=exchange_buffer,
            max_open_liability=max_open_liability if max_open_liability > 0 else None,
            require_positive_profit=require_positive_profit,
        )
    
    fetch_clicked = st.button("Fetch opportunities", type="primary")


async def _fetch(
    sport_key: str,
    mode: OpportunityMode,
    stake: float,
    commission: float,
    threshold: int,
    min_liquidity_only: bool,
    bankroll_policy: BankrollPolicy | None,
    available_cash: float | None,
    exchange_balance: float | None,
    open_liability: float,
) -> list[Opportunity]:
    exchange = BetfairClient(
        app_key=settings.betfair.app_key,
        username=settings.betfair.username,
        password=settings.betfair.password,
    )
    bookmaker = TheOddsAPIClient(api_key=settings.odds.the_odds_api_key)
    try:
        await exchange.login()
        return await find_opportunities(
            bookmaker=bookmaker,
            exchange=exchange,
            sport_key=sport_key,
            mode=mode,
            stake=stake,
            commission=commission,
            fuzzy_threshold=threshold,
            max_time_delta_minutes=settings.max_event_time_delta_minutes,
            min_liquidity_only=min_liquidity_only,
            bankroll_policy=bankroll_policy,
            available_cash=available_cash,
            exchange_balance=exchange_balance,
            open_liability=open_liability,
        )
    finally:
        await asyncio.gather(bookmaker.aclose(), exchange.aclose())


if fetch_clicked:
    if not settings.betfair.configured:
        st.error("Betfair credentials are missing — set BETFAIR_APP_KEY/USERNAME/PASSWORD in .env")
    elif not settings.odds.the_odds_api_key:
        st.error("THE_ODDS_API_KEY is missing — set it in .env")
    else:
        with st.spinner("Fetching odds and computing opportunities..."):
            try:
                results = asyncio.run(
                    _fetch(
                        sport,
                        mode,
                        stake,
                        commission,
                        threshold,
                        min_liquidity_only,
                        bankroll_policy,
                        available_cash,
                        exchange_balance,
                        open_liability,
                    )
                )
            except Exception as exc:  # surface API/auth errors directly in the UI
                st.error(f"Failed to fetch opportunities: {exc}")
                results = []

        if not results:
            st.info("No opportunities found for the current filters.")
        else:
            df = pd.DataFrame([r.__dict__ for r in results])
            df["mode"] = df["mode"].apply(lambda m: m.value)
            df["liquidity_sufficient"] = df["liquidity_sufficient"].map({True: "OK", False: "Insufficient"})

            best = df.iloc[0]
            col1, col2, col3 = st.columns(3)
            col1.metric("Best rating", f"{best['rating_percentage']:.2f}%")
            col2.metric("Event", best["event_name"])
            col3.metric("Lay stake required", f"£{best['lay_stake']:.2f}")

            st.dataframe(
                df[
                    [
                        "event_name",
                        "selection_name",
                        "bookmaker",
                        "exchange",
                        "back_odds",
                        "lay_odds",
                        "lay_stake",
                        "liability",
                        "rating_percentage",
                        "liquidity_sufficient",
                        "match_confidence",
                        "start_time",
                    ]
                ],
                use_container_width=True,
                hide_index=True,
            )
else:
    st.info("Set your filters in the sidebar and click **Fetch opportunities** to begin.")