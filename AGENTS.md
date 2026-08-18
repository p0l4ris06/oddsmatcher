# Project Context

Oddsmatcher: matched betting / arbitrage rating engine. Fuzzy-matches
fixtures/selections between a licensed bookmaker odds aggregator and a
betting exchange, computes qualifying-bet and free-bet (SNR) ratings, and
flags opportunities where the required lay stake exceeds exchange liquidity.

## Architecture

- `core/entity_resolution.py` — rapidfuzz fixture/selection matching, gated
  on name similarity AND kickoff-time proximity (name alone isn't safe —
  reverse fixtures and repeat meetings collide on name).
- `core/math_engine.py` — qualifying-bet & free-bet SNR formulas, pure functions.
- `core/matcher.py` — orchestrates: async, concurrent bookmaker+exchange
  fetch via `asyncio.gather`, then matches and rates.
- `core/exchanges/betfair.py` — Betfair Exchange API-NG, async httpx client,
  TTL-cached fixture listings (never prices). Implemented and working.
- `core/exchanges/smarkets.py` — same pattern, **not independently
  verified** — see "Needs attention" below.
- `core/bookmakers/odds_api.py` — The Odds API v4. Implemented and working.
- `core/bookmakers/oddspapi.py` — stub only, see below.
- `main.py` — FastAPI; clients created and logged in once via a `lifespan`
  hook, not per-request.
- `app.py` — Streamlit; deliberately does NOT persist an `httpx.AsyncClient`
  across reruns (see module docstring — cross-event-loop bugs), re-logs-in
  inside one `asyncio.run()` per fetch instead.

## Conventions

- All I/O is async (`httpx.AsyncClient`), one client instance per provider
  reused for its lifetime — don't revert to sync `httpx.get`/`.post`.
- `get_market_odds()` implementations return NEW `Event`/`Selection`
  objects, never mutate their input in place — cached fixture lists are
  shared across concurrent callers and depend on this not changing.
- Prices and liquidity are never cached — only fixture/market listings are
  (`core/cache.py`). Don't extend caching to anything price-bearing.
- `pytest` — 14 tests. `tests/test_matcher.py` has a wall-clock regression
  test proving the bookmaker+exchange fetch actually runs concurrently;
  don't let that regress silently.

## Needs attention

- `core/exchanges/smarkets.py` — login/listing endpoint semantics were
  pieced together from secondary sources, not a first-hand read of
  docs.smarkets.com. Verify before trusting it.
- `core/bookmakers/oddspapi.py` — pure stub. No verified endpoint details
  were available when this was written; fill in from OddsPapi's actual
  dashboard docs rather than guessing.
- No live order placement exists — this only surfaces/rates opportunities.

## Don't

- Don't reintroduce direct bookmaker-SPA scraping or bot-evasion tooling
  (TLS fingerprint spoofing, header/proxy rotation). The original brief
  called for it; it was deliberately replaced with licensed APIs (Betfair,
  Smarkets, The Odds API). If that gets revisited, it should be a conscious
  call someone actually makes, not a silent reversion.

## Running it

```
pip install -r requirements.txt
cp .env.example .env   # needs Betfair + Odds API keys at minimum
streamlit run app.py   # or: uvicorn main:app --reload
pytest
```

See `HANDOFF.md` for a more narrative orientation, `README.md` for full setup.
