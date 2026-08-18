# Handoff: Oddsmatcher

Quick orientation for picking this up — full detail is in README.md.

## What this is

Matched betting / arbitrage rating engine. Fuzzy-matches fixtures and
selections between a licensed bookmaker odds aggregator and a betting
exchange, computes qualifying-bet and free-bet (SNR) ratings, and flags any
opportunity where the required lay stake exceeds available exchange
liquidity. Ships as a FastAPI JSON backend and a Streamlit dashboard.

## Done and tested (14/14 passing, `pytest`)

- `core/entity_resolution.py`, `core/math_engine.py`, `core/matcher.py` —
  fully implemented, including a regression test proving the bookmaker and
  exchange fetches actually run concurrently, not just that the code reads
  like they should.
- `core/exchanges/betfair.py` — official API-NG, async, connection-pooled,
  short-TTL cache on fixture listings only (never on prices/liquidity).
- `core/bookmakers/odds_api.py` — The Odds API v4, async.
- `main.py` / `app.py` — both wired through the above and working.

## Not done — needs your eyes specifically

- `core/exchanges/smarkets.py` — structurally sound but **not independently
  verified**: I only had secondary sources on Smarkets' login/listing
  semantics, not a first-hand read of docs.smarkets.com. Check it against
  the live reference before trusting it.
- `core/bookmakers/oddspapi.py` — pure stub. Everything I found on OddsPapi
  was their own marketing copy, not an API reference, so I left it rather
  than hand over fabricated endpoint URLs.
- No live order placement — this surfaces and rates opportunities; actually
  placing the back/lay bets is manual, or a next feature to build.

## One scope decision worth knowing about

The original brief specified scraping bookmaker SPAs directly, with
TLS-fingerprint spoofing to get past bot detection. That part isn't here —
it's replaced with The Odds API (licensed aggregator). Flagging this so it
doesn't get quietly "restored" without someone deciding that's actually
wanted.

## Running it

```
pip install -r requirements.txt
cp .env.example .env   # fill in Betfair + Odds API keys at minimum
streamlit run app.py   # or: uvicorn main:app --reload
pytest
```
