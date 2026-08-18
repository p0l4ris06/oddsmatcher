# OddsPapi API research notes

Research date: 2026-08-18

## Executive summary

OddsPapi currently publishes two official API generations:

- **Public/self-service REST v4**, hosted at `https://api.oddspapi.io`, with API-key query authentication. This is the clearest target for the existing `core/bookmakers/oddspapi.py` adapter.[1][4]
- **B2B v5**, whose REST snapshots use `https://v5.oddspapi.io/{lang}` and whose real-time feed uses `wss://v5.oddspapi.io/ws`. The WebSocket login message includes `{"type":"login","apiKey":"..."}`.[2][3]

The notes below focus on v4 because it has a documented single-fixture odds endpoint and fits the project's current request/response provider interface.

## Authentication

Every v4 endpoint requires an API key passed as the `apiKey` **query parameter**. The documentation examples use URLs such as:

```text
https://api.oddspapi.io/v4/tournaments?sportId=10&apiKey=YOUR_API_KEY
```

There is no bearer-token or custom-header flow documented for v4.[1]

Recommended `httpx` pattern:

```python
response = await client.get(
    "https://api.oddspapi.io/v4/odds",
    params={
        "apiKey": api_key,
        "fixtureId": fixture_id,
        "bookmakers": "pinnacle,bet365",
        "oddsFormat": "decimal",
    },
)
response.raise_for_status()
```

## Standard discovery and odds flow

### 1. Find sports/tournaments

The overview demonstrates:

```text
GET /v4/tournaments?sportId=10&apiKey=...
```

Tournament objects contain fields such as `tournamentId`, `tournamentSlug`, `tournamentName`, category metadata, and live/upcoming/future fixture counts.[1]

### 2. Find fixtures

```text
GET /v4/fixtures
```

Useful parameters include `sportId`, `tournamentId`, `participantId`, `from`, `to`, `statusId`, `hasOdds`, and comma-separated `bookmakers`. The documented status IDs are `0` not started, `1` live, `2` finished, and `3` cancelled.[5]

Important constraint: a request using only `sportId` must also provide a tournament/participant or a `from` and `to` range no more than 10 days apart. Fixture responses are JSON arrays and include participant names, `fixtureId`, `startTime`, status, tournament/category metadata, and `hasOdds`.[5]

### 3. Fetch current/live odds for one fixture

```text
GET /v4/odds
```

Required parameter:

- `fixtureId` — OddsPapi fixture identifier.

Optional parameters:

- `bookmakers` — comma-separated bookmaker slugs; omitted means all available books.
- `oddsFormat` — `fractional`, `decimal`, or `american`.
- `language` — translated labels.
- `verbosity` — response detail level.[4]

Example:

```text
GET /v4/odds?fixtureId=id1000003969653792&bookmakers=pinnacle&language=en&verbosity=3&apiKey=YOUR_API_KEY
```

The endpoint is documented for detailed current odds and can return pre-game or in-play data, as indicated by top-level `statusId`/`statusName` values. OddsPapi's official integration guide also uses this endpoint after finding fixtures with `hasOdds=true`.[4][5]

### Bulk alternative

```text
GET /v4/odds-by-tournaments?bookmaker=pinnacle&tournamentIds=17,8&apiKey=...
```

This returns a JSON array of fixtures with nested bookmaker odds, and may be more request-efficient than calling `/v4/odds` fixture by fixture when one bookmaker and several tournaments are sufficient.[1]

## JSON response structure

`GET /v4/odds` returns one fixture object. Key top-level fields include:

```json
{
  "fixtureId": "id1000003969653792",
  "participant1Id": 1302,
  "participant2Id": 4872,
  "participant1Name": "FC Fredericia",
  "participant2Name": "Vejle BK",
  "sportId": 10,
  "tournamentId": 39,
  "statusId": 0,
  "statusName": "Pre-Game",
  "hasOdds": true,
  "startTime": "2026-04-13T17:00:00.000Z",
  "updatedAt": "2026-04-08T18:00:30.461Z",
  "bookmakerOdds": {}
}
```

The odds tree is map-based rather than array-based:

```text
bookmakerOdds
  -> bookmaker slug
     -> markets
        -> market ID
           -> outcomes
              -> outcome ID
                 -> players
                    -> player ID (usually "0" for standard team markets)
                       -> price and metadata
```

A standard price leaf contains fields including:

```json
{
  "active": true,
  "betslip": null,
  "bookmakerOutcomeId": "home",
  "changedAt": "2026-04-13T09:00:11.194Z",
  "limit": 125,
  "playerName": null,
  "price": 4.01,
  "priceAmerican": "301",
  "priceFractional": "301/100",
  "mainLine": false,
  "exchangeMeta": null
}
```

`price` is decimal odds. The response also returns American and fractional representations regardless of the requested `oddsFormat`. Market and bookmaker records expose activity/suspension fields that should be checked before producing selections.[4]

## Mapping considerations for this project

A future implementation of `OddsPapiClient.get_odds()` will need to:

1. Map this project's generic sport key to an OddsPapi numeric `sportId` (prefer discovery through `/v4/sports`, then cache the metadata).
2. Query `/v4/fixtures` over a bounded date range with `hasOdds=true`.
3. Fetch `/v4/odds` for each relevant fixture, or use `/v4/odds-by-tournaments` for a bulk single-bookmaker workflow.
4. Build the event name positionally from `participant1Name` and `participant2Name` so the entity resolver can preserve home/away order.
5. Select only the desired head-to-head market IDs. Market IDs are numeric strings and sport-dependent, so they should be resolved from `/v4/markets` rather than assumed globally.
6. Ignore suspended/inactive bookmaker markets and inactive selections.
7. Convert each bookmaker into its own normalized `Event`, matching the behavior of `TheOddsAPIClient`.

The exact market-ID mapping should be verified from the official `GET markets` endpoint before implementation; the response shape is documented, but this research did not assume that one hard-coded ID represents match odds across every sport.[7]

## Quotas and throttling

- `GET /v4/odds` has a documented **500 ms endpoint cooldown**.[4]
- `GET /v4/fixtures` has a documented **2,000 ms endpoint cooldown**.[5]
- Each call to `/v4/fixtures`, `/v4/odds`, and `/v4/odds-by-tournaments` consumes one monthly request, regardless of response size or whether it returns a 4xx/5xx after endpoint processing.[6]
- Exhausted quotas return HTTP `429` with code `REQUEST_LIMIT_EXCEEDED`; `/v4/account` remains available for checking usage.[6]

This makes per-fixture fan-out potentially expensive. The client should cache sports, tournaments, and market metadata, obey endpoint cooldowns, and prefer bulk tournament requests when appropriate. Price-bearing odds responses should **not** be cached in this project.

## Open questions before implementation

- Which bookmakers should be requested by default for the oddsmatcher use case?
- Should generic sports scan all active tournaments, or use a configured allow-list?
- Which `/v4/markets` records correspond to each sport's head-to-head market?
- Does the user's subscription include in-play REST data, or should live use move to the v5 WebSocket feed?
- What concurrency policy best satisfies both the endpoint cooldowns and monthly quota?

## Sources

[1] https://oddspapi.io/en/docs — OddsPapi v4 documentation overview
[2] https://docs.oddspapi.io/api-reference/overview — OddsPapi v5 REST API overview
[3] https://docs.oddspapi.io/quickstart — OddsPapi v5 quickstart
[4] https://oddspapi.io/en/docs/get-odds — OddsPapi v4 GET odds
[5] https://oddspapi.io/en/docs/get-fixtures — OddsPapi v4 GET fixtures
[6] https://oddspapi.io/en/docs/requests-and-quota — OddsPapi v4 requests and quota
[7] https://docs.oddspapi.io/llms.txt — OddsPapi documentation index
