# Oddsmatcher

A matched betting / arbitrage rating engine: pulls odds from a licensed bookmaker
aggregator and a betting exchange, reconciles fixture and selection naming across
them with fuzzy matching, and computes qualifying-bet and free-bet (SNR) ratings —
served via either a FastAPI JSON backend or a Streamlit dashboard.

## What changed from the original brief, and why

The original spec's data ingestion layer called for parsing bookmakers' internal
SPA endpoints directly, with TLS-fingerprint spoofing (`curl_cffi`) specifically to
get past Cloudflare/DataDome/Akamai bot mitigation, plus systematic header/proxy
rotation to dodge IP bans. That's the one piece I won't build: it's not really
"data ingestion" at that point, it's tooling built to defeat the access controls a
site has deliberately put up, against endpoints that were never meant to be hit
programmatically — regardless of how reasonable the end goal is.

Everything downstream of ingestion — fuzzy entity resolution, the qualifying-bet
and free-bet SNR formulas, the liquidity check, the dashboard — was never the
problem, and all of it is built out below, fully working.

Ingestion is now:

- **Exchange odds**: the official Betfair Exchange API (and an optional Smarkets
  client), both authenticated, ToS-sanctioned integrations built for exactly this
  use case.
- **Bookmaker odds**: [The Odds API](https://the-odds-api.com), a licensed
  third-party aggregator, instead of hitting each bookmaker's SPA directly.

## Architecture

```
core/
  models.py              shared Event/Selection/Opportunity types
  entity_resolution.py   fuzzy fixture + selection matching (rapidfuzz)
  math_engine.py         qualifying bet & free bet (SNR) formulas, liquidity check
  matcher.py             orchestrates the above into ranked Opportunity lists
  exchanges/
    betfair.py            Betfair Exchange API (API-NG) — implemented, working
    smarkets.py           Smarkets Trading API — skeleton, needs doc verification
  bookmakers/
    odds_api.py            The Odds API — implemented, working
main.py                  FastAPI backend
app.py                   Streamlit dashboard
tests/                   pytest coverage for the math engine and entity resolution
```

## Performance

Everything I/O-bound is `async` and runs on `httpx.AsyncClient`, for two reasons:

- **Concurrency**: `matcher.find_opportunities` fetches the bookmaker odds and the
  exchange fixture list at the same time (`asyncio.gather`), not back-to-back.
  Exchange prices are fetched afterwards, and only for fixtures that matched.
  `tests/test_matcher.py` has a regression test that actually measures this rather
  than just trusting the code reads right.
- **Connection reuse**: each client holds one `httpx.AsyncClient` for its whole
  lifetime instead of opening a fresh connection (and, for Betfair, a fresh login)
  per call.

That second point plays out differently in the two entry points:

- **`main.py` (FastAPI)**: clients are created and logged in once, at server
  startup, via a `lifespan` hook — not on first request. If you run with
  `--workers 4`, that's 4 separate processes, so 4 separate Betfair logins at
  startup, each with its own persistent connection.
- **`app.py` (Streamlit)**: Streamlit reruns the whole script per interaction with
  no persistent event loop across reruns, and caching an `AsyncClient` across
  separate `asyncio.run()` calls is a good way to hit "attached to a different
  loop" errors. So the dashboard takes the simpler, more robust path — fresh
  client, fresh login, inside one `asyncio.run()` per "Fetch opportunities" click.
  Worse per-click latency, but correctness over cleverness for something driven by
  a human clicking a button occasionally rather than a server under load.

One caching layer was added, and it's deliberately narrow: `core/cache.py` is a
small TTL cache used **only** for fixture/market listings (`listMarketCatalogue`
on Betfair, event listings on Smarkets) — data that changes on the order of hours,
not seconds. Prices and liquidity are never cached; `get_market_odds` always hits
the API fresh and returns new `Event`/`Selection` objects rather than mutating its
input, so a cached fixture list stays safe to hand to concurrent callers without
one request's price fetch corrupting another's.

What I didn't touch: the fuzzy-matching loops in `entity_resolution.py` are
`O(bookmaker_events × exchange_events)`, which looks like an obvious optimisation
target but isn't actually one here — at the event volumes one sport/day produces
(tens, not thousands), that loop runs in milliseconds. The API round-trips
dominate total latency by a wide margin, which is what the changes above target.

## Setup

```bash
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

### 1. Betfair account & API key

1. Register/verify a Betfair account and fund it.
2. Apply for an Application Key at [developer.betfair.com](https://developer.betfair.com).
   The **Delayed** key is free and fine for development. The **Live** key (needed
   for real prices and actual betting) carries a one-off ~£499 activation fee,
   debited from your Betfair account — see their
   [API cost FAQ](https://support.developer.betfair.com/hc/en-us/articles/115003864531).
3. Put `BETFAIR_USERNAME`, `BETFAIR_PASSWORD`, and `BETFAIR_APP_KEY` in `.env`.

This project uses interactive login for simplicity. Betfair's docs also describe
certificate-based login as the more robust option for unattended bots — worth
switching to if you're running this continuously rather than interactively.

### 2. The Odds API key

Sign up at [the-odds-api.com](https://the-odds-api.com) for a free key (500
credits/month at time of writing — each call costs `markets × regions` credits,
so keep queries narrow while testing). Put it in `THE_ODDS_API_KEY`.

Use a league key such as `soccer_epl` where you can: it costs one credit per
fetch. The generic `soccer` fetches every active football league at one credit
each. The daemon defaults to `soccer_epl` (`ODDS_SPORTS`), but at its default
300-second interval even that uses 288 credits a day, so raise
`SCRAPER_INTERVAL_SECONDS` on the free tier. The credits left are logged after
each fetch.

Coverage is roughly 40 mainstream UK/EU/US bookmakers; it doesn't include
Betfair Exchange or sharp books, which is fine here since the exchange side is
handled separately.

### 3. Smarkets (optional)

Only needed if you want a second exchange. Requires a verified account and
approved API access (one-off ~£150 admin fee) — see
[Smarkets' API access page](https://help.smarkets.com/hc/en-gb/articles/34697834941085).
Treat `core/exchanges/smarkets.py` as a starting point to verify against
[docs.smarkets.com](https://docs.smarkets.com/), not a finished client.

## Running it

Streamlit dashboard (interactive, for testing/debugging):

```bash
streamlit run app.py
```

FastAPI backend (headless):

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
# GET /opportunities?sport=soccer_epl&mode=qualifying&stake=50&commission=0.05
```

## Running the tests

```bash
pytest
```

## Notes

- Matched betting and arbitrage betting between a bookmaker and an exchange are
  standard, legal personal-finance techniques in the UK — this isn't the part
  that needed changing. What bookmakers themselves tolerate varies: some
  actively expect it from free-bet offers, others restrict accounts that do it
  a lot. That's a matter between you and each bookmaker's terms, not something
  this code can resolve for you.
- Rate limits are real on all three APIs used here (Betfair, Smarkets, The Odds
  API) — the credit/request-based free tiers are meant for exactly the personal-
  scale use this project targets, not high-frequency polling. Cache aggressively
  and poll on a sane interval rather than tight-looping `find_opportunities`.
- I'm not a lawyer; the above is general information, not legal advice specific
  to your situation or jurisdiction.
