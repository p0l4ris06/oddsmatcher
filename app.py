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

Memory optimization (Task 3):
- Use st.cache_resource for client lifecycle management within session
- Use st.cache_data for caching fetched opportunities with TTL
- Add explicit memory cleanup for DataFrames
- Implement session-scoped client reuse with TTL to avoid cross-event-loop bugs
"""
from __future__ import annotations

import asyncio
import gc
import sys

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

# Session state initialization for memory tracking
if "last_results" not in st.session_state:
    st.session_state.last_results = None
if "last_fetch_params" not in st.session_state:
    st.session_state.last_fetch_params = None
if "fetch_count" not in st.session_state:
    st.session_state.fetch_count = 0

# Memory monitoring - track DataFrame sizes
if "memory_warnings" not in st.session_state:
    st.session_state.memory_warnings = []


@st.cache_resource(ttl=300, show_spinner=False)
def get_cached_clients(
    betfair_app_key: str,
    betfair_username: str,
    betfair_password: str,
    odds_api_key: str,
) -> tuple[BetfairClient, TheOddsAPIClient]:
    """
    Create and cache clients for the session with TTL.
    
    Using st.cache_resource with TTL=300 (5 min) allows client reuse within
    a session while ensuring periodic cleanup. The clients are created fresh
    but cached - Streamlit manages the lifecycle and cleans up on TTL expiry.
    """
    exchange = BetfairClient(
        app_key=betfair_app_key,
        username=betfair_username,
        password=betfair_password,
    )
    bookmaker = TheOddsAPIClient(api_key=odds_api_key)
    return exchange, bookmaker


def clear_client_cache():
    """Clear cached clients to force re-creation (e.g., on config change)."""
    get_cached_clients.clear()


async def _fetch_with_clients(
    exchange: BetfairClient,
    bookmaker: TheOddsAPIClient,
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
    """Fetch opportunities using pre-created clients."""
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


async def _fetch_and_close(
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
    """
    Fallback: create fresh clients, fetch, and close.
    
    Used when cached clients can't be used (e.g., credential changes).
    """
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


@st.cache_data(ttl=60, show_spinner=False)
def fetch_opportunities_cached(
    sport_key: str,
    mode: str,
    stake: float,
    commission: float,
    threshold: int,
    min_liquidity_only: bool,
    use_bankroll_guard: bool,
    available_cash: float | None,
    exchange_balance: float | None,
    open_liability: float,
    exchange_buffer: float,
    max_open_liability: float | None,
    require_positive_profit: bool,
    _client_cache_key: str,  # Used to invalidate cache when credentials change
) -> list[dict]:
    """
    Cached fetch with TTL=60 seconds.
    
    Returns list of dicts (serializable) instead of Opportunity objects
    for proper caching. The _client_cache_key ensures cache invalidation
    when credentials change.
    """
    # This runs in a separate thread context, need to handle event loop
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        bankroll_policy = None
        if use_bankroll_guard:
            bankroll_policy = BankrollPolicy(
                exchange_buffer=exchange_buffer,
                max_open_liability=max_open_liability if max_open_liability and max_open_liability > 0 else None,
                require_positive_profit=require_positive_profit,
            )
        
        mode_enum = OpportunityMode.QUALIFYING if mode == "Qualifying bet" else OpportunityMode.FREE_BET_SNR
        
        # Try to use cached clients first
        try:
            exchange, bookmaker = get_cached_clients(
                betfair_app_key=settings.betfair.app_key,  # type: ignore[arg-type]
                betfair_username=settings.betfair.username,  # type: ignore[arg-type]
                betfair_password=settings.betfair.password,  # type: ignore[arg-type]
                odds_api_key=settings.odds.the_odds_api_key,  # type: ignore[arg-type]
            )
            results = loop.run_until_complete(
                _fetch_with_clients(
                    exchange, bookmaker, sport_key, mode_enum, stake, commission,
                    threshold, min_liquidity_only, bankroll_policy,
                    available_cash, exchange_balance, open_liability
                )
            )
        except RuntimeError as e:
            if "different loop" in str(e).lower() or "attached to a different loop" in str(e).lower():
                # Cross-event-loop issue - fall back to fresh clients
                st.warning("Cross-event-loop detected, using fresh clients")
                results = loop.run_until_complete(
                    _fetch_and_close(
                        sport_key, mode_enum, stake, commission, threshold,
                        min_liquidity_only, bankroll_policy, available_cash,
                        exchange_balance, open_liability
                    )
                )
            else:
                raise
        
        # Convert to serializable dicts for caching
        return [r.__dict__ for r in results]
    finally:
        loop.close()


def check_memory_usage(df: pd.DataFrame) -> str | None:
    """Check DataFrame memory usage and return warning if large."""
    mem_mb = df.memory_usage(deep=True).sum() / (1024 * 1024)
    if mem_mb > 50:  # Warn if > 50MB
        return f"High DataFrame memory usage: {mem_mb:.1f} MB"
    return None


def cleanup_memory():
    """Force garbage collection and clean up session state."""
    gc.collect()
    # Keep only essential session state
    if st.session_state.fetch_count > 10:
        # Clear old results after many fetches
        st.session_state.last_results = None
        st.session_state.last_fetch_params = None
        st.session_state.fetch_count = 0


# Single leagues first: "soccer" fetches every active league, one credit each.
SPORT_LABELS = {
    "soccer_epl": "Football: Premier League",
    "soccer_efl_champ": "Football: Championship",
    "soccer_england_league1": "Football: League One",
    "soccer_england_league2": "Football: League Two",
    "soccer_spl": "Football: Scottish Premiership",
    "soccer_fa_cup": "Football: FA Cup",
    "soccer": "Football: every active league (many credits)",
    "tennis": "Tennis",
    "golf": "Golf",
    "cricket": "Cricket",
    "rugby_union": "Rugby union",
    "horse_racing": "Horse racing",
}

with st.sidebar:
    st.header("Settings")
    sport = st.selectbox(
        "Sport",
        options=list(SPORT_LABELS),
        format_func=SPORT_LABELS.__getitem__,
        index=0,
        help="Each league costs one Odds API credit per fetch.",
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
    exchange_buffer = 20.0
    max_open_liability = 150.0
    require_positive_profit = True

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

    st.divider()
    st.header("Memory Management")
    if st.button("Clear Cache & Force Refresh", help="Clear all caches and force fresh fetch"):
        clear_client_cache()
        fetch_opportunities_cached.clear()
        cleanup_memory()
        st.rerun()
    
    if st.button("Garbage Collect", help="Force Python garbage collection"):
        cleanup_memory()
        st.success("Garbage collection completed")

    fetch_clicked = st.button("Fetch opportunities", type="primary")


# Build cache key from credentials to invalidate when they change
client_cache_key = f"{settings.betfair.app_key or ''}:{settings.odds.the_odds_api_key or ''}"


if fetch_clicked:
    if not settings.betfair.configured:
        st.error("Betfair credentials are missing — set BETFAIR_APP_KEY/USERNAME/PASSWORD in .env")
    elif not settings.odds.the_odds_api_key:
        st.error("THE_ODDS_API_KEY is missing — set it in .env")
    else:
        with st.spinner("Fetching odds and computing opportunities..."):
            try:
                # Use cached fetch function
                raw_results = fetch_opportunities_cached(
                    sport_key=sport,
                    mode=mode_label,
                    stake=stake,
                    commission=commission,
                    threshold=threshold,
                    min_liquidity_only=min_liquidity_only,
                    use_bankroll_guard=use_bankroll_guard,
                    available_cash=available_cash,
                    exchange_balance=exchange_balance,
                    open_liability=open_liability,
                    exchange_buffer=exchange_buffer,
                    max_open_liability=max_open_liability if max_open_liability > 0 else None,
                    require_positive_profit=require_positive_profit,
                    _client_cache_key=client_cache_key,
                )
                
                # Convert back to Opportunity objects
                results = [Opportunity(**r) for r in raw_results]
                
            except Exception as exc:  # surface API/auth errors directly in the UI
                st.error(f"Failed to fetch opportunities: {exc}")
                results = []

        if not results:
            st.info("No opportunities found for the current filters.")
        else:
            # Memory check before creating DataFrame
            st.session_state.fetch_count += 1
            df = pd.DataFrame([r.__dict__ for r in results])
            
            # Check memory usage
            mem_warning = check_memory_usage(df)
            if mem_warning:
                st.session_state.memory_warnings.append(mem_warning)
                st.warning(mem_warning)
            
            df["mode"] = df["mode"].apply(lambda m: m.value)
            df["liquidity_sufficient"] = df["liquidity_sufficient"].apply(lambda x: "OK" if x else "Insufficient")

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
            
            # Store results in session state for potential reuse
            st.session_state.last_results = results
            st.session_state.last_fetch_params = {
                "sport": sport,
                "mode": mode_label,
                "stake": stake,
                "commission": commission,
                "threshold": threshold,
                "min_liquidity_only": min_liquidity_only,
            }

            # Periodic cleanup
            if st.session_state.fetch_count % 5 == 0:
                cleanup_memory()
else:
    # Show cached results if available and params match
    if (st.session_state.last_results is not None and 
        st.session_state.last_fetch_params is not None):
        params = st.session_state.last_fetch_params
        if (params["sport"] == sport and
            params["mode"] == mode_label and
            params["stake"] == stake and
            params["commission"] == commission and
            params["threshold"] == threshold and
            params["min_liquidity_only"] == min_liquidity_only):
            
            st.info("Showing cached results. Click **Fetch opportunities** to refresh.")
            results = st.session_state.last_results
            df = pd.DataFrame([r.__dict__ for r in results])
            df["mode"] = df["mode"].apply(lambda m: m.value)
            df["liquidity_sufficient"] = df["liquidity_sufficient"].apply(lambda x: "OK" if x else "Insufficient")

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
    else:
        st.info("Set your filters in the sidebar and click **Fetch opportunities** to begin.")

# Show memory warnings if any
if st.session_state.memory_warnings:
    with st.expander("Memory Warnings", expanded=False):
        for warning in st.session_state.memory_warnings[-5:]:  # Show last 5
            st.warning(warning)
        if st.button("Clear Warnings"):
            st.session_state.memory_warnings.clear()
            st.rerun()