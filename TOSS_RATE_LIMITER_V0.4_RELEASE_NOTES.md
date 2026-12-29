# Toss RateLimiter v0.4 — release notes

## Scope
This release replaces the prior per-client retry-only behavior with a project-wide SQLite coordinator shared by all TossClient instances and OS processes.

## Changes
- SQLite-backed atomic request gate by local rate-limit group.
- Shared OAuth access-token cache. Toss's current auth reference states that each client has one valid access token and issuing a new one immediately invalidates the previous token.
- Captures the four documented 429 headers: Retry-After, X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset.
- Logs timestamp, PID, work_id, attempt, method, endpoint, local group, HTTP status, requestId, response error code, elapsed milliseconds, and raw header values.
- Retry-After first; X-RateLimit-Reset second; bounded exponential fallback otherwise; jitter; shared cooldown across processes.
- Configurable client-side safety spacing through TOSS_RATE_MIN_INTERVAL_SECONDS (default 0.25 seconds). This is not represented as Toss's published quota.
- Runtime SQLite database is excluded from Git and stores OAuth access token; on POSIX the database file is chmod 0600.

## Group mapping and uncertainty
- `/api/v1/prices` -> `MARKET_DATA` (confirmed in current public OpenAPI).
- `/api/v1/candles` -> `MARKET_DATA_CHART` (confirmed).
- `/api/v1/sectors...` -> `SECTOR_DATA_UNSPECIFIED` (local conservative bucket only; the currently retrievable public OpenAPI JSON did not include these sector paths, so no Toss group name is assumed).
- `/api/v1/rankings` -> `RANKING_UNSPECIFIED` until a current official group is confirmed.

## Validation
- `python -m pytest -q project2/tests`: 21 passed.
- Python compile checks passed for Toss client, limiter, P2 collectors, and server.
- Mock tests cover shared SQLite coordination across separate OS processes; no deliberate load was sent to the live Toss API.
- Live Toss authentication and API behavior remain to be confirmed on the user's PC using the user's own `.env`.
