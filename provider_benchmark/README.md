# Toss REST / Kiwoom WebSocket provider benchmark

This isolated tool benchmarks Toss `/api/v1/prices` snapshots and Kiwoom's
read-only `0B` trade-event stream. It does not modify P1/P2/P3 application
code. Live Toss mode reuses P1's `TossClient` and shared rate limiter; this
means a live run consumes the configured account quota and writes limiter,
request-event, and OAuth-cache state to the configured limiter database.

## Safety modes

- `--mode cache` is the default. It performs no network or credential access and
  replays only this tool's benchmark cache.
- Any external API or WebSocket call requires both `--mode live` and
  `--confirm-live-api`. Do not use this mode until the separate live-test step
  is approved and scheduled.
- Fake-client tests use a fake HTTP session and a temporary SQLite limiter
  database. They do not issue real tokens, contact providers, or open sockets.
- Live snapshots are written to the isolated `data/cache/provider_benchmark/`
  path. Existing price CSVs and P1/P2 quote caches are not read, cleared, or
  written by this tool. The shared Toss limiter database is the exception
  described above.
- Provider response bodies, token values, keys, and authorization headers are
  excluded from benchmark output and error records.

## Freeze one common symbol list

Create the input before running either provider. Include all intended test
symbols, including any that might fail at either provider. Do not derive the
list from a quote-only output that omitted failed symbols.

```powershell
python -m provider_benchmark create-universe `
  --input-csv path\to\frozen_symbols.csv `
  --output provider_benchmark\fixtures\universe.json `
  --universe-id session-a-2026-12-16
```

The CSV needs a `stk_cd`, `symbol`, or `code` column. Codes are normalized to
six digits. Duplicate and invalid codes are rejected. Input order is
preserved, and the JSON records a SHA256 over that ordered list. T10/T30/T50/
T100 use the first 10/30/50/100 symbols. Each provider receives the same list
for a given scope; the JSON and per-symbol CSV include the scope hash.

## Session labels

`intraday` is accepted only on weekdays from 09:00 through 15:29 KST;
`after_hours` is rejected during that interval. This catches obvious label/time
mismatches before any result is written or live adapter is created. No exchange
holiday calendar or actual market-state API is consulted, so output explicitly
sets `market_state` to `unverified`. A weekday holiday or special session still
requires operator confirmation. Tests inject virtual datetimes and do not
depend on the host clock.

## Commands

Install the isolated runtime dependencies if they are not already available:

```powershell
python -m pip install -r provider_benchmark\requirements.txt
```

Cache replay (no external access):

```powershell
python -m provider_benchmark run `
  --universe provider_benchmark\fixtures\universe.json `
  --session after_hours `
  --mode cache
```

Future live run (requires a separately approved test window and credentials):

```powershell
python -m provider_benchmark run `
  --universe provider_benchmark\fixtures\universe.json `
  --session intraday `
  --mode live `
  --confirm-live-api `
  --scopes 10,30,50,100 `
  --rounds 2 `
  --duration 20 `
  --poll-interval 2
```

The runner is sequential, never concurrent. It alternates provider start order
by scope and round; use an even `--rounds` value to balance first-provider
position within each scope. Run only one live benchmark per account at a time,
and coordinate with P1/P2 Toss traffic. Toss polls continue to use the existing
shared limiter and its 429 backoff. Review account limits and ensure all
processes resolve the same absolute limiter DB path before a live run. Results
are written to separate
`data/processed/provider_benchmarks/intraday/` and
`data/processed/provider_benchmarks/after_hours/` directories.

## Metric semantics

- **Toss snapshot metrics:** `snapshot_count`, `snapshot_coverage_pct`,
  `first_snapshot_ms`, `all_snapshots_first_received_ms`, and
  `missing_snapshot_count` describe valid price snapshots in the REST response.
- **Kiwoom registration:** `registration_group_requested_count` and
  `registration_group_accepted_count` count REG groups. The API does not expose
  per-symbol acceptance in this response, so `registration_accepted_symbol_count`
  is null and detail rows say `individual_ack_unavailable`.
- **Kiwoom stream metrics:** `trade_event_received_symbol_count` counts unique
  symbols with a 0B event; `trade_event_count` counts all events;
  `valid_trade_price_symbol_count` counts unique symbols with a normalized
  price; `valid_trade_price_event_count` counts valid price events;
  `no_trade_event_symbol_count` counts symbols with no event. A received event
  with a missing or malformed price is an event but not a valid price. A symbol
  with no event is not an API error or a REST snapshot miss. Malformed REAL
  frames and events have separate counters.
  `no_trade_event_symbol_count` is available only when a REG acknowledgement
  started the observation window; before that it is null, with a failure reason
  retained per symbol.
- There is no shared `received_ratio_pct`. Toss snapshot coverage and Kiwoom
  trade-event coverage have separate names and must not be compared as if they
  measured the same availability property. After-hours event coverage is
  expected to be low when no trades occur.
- **`data_age_ms`:** local receive time minus the provider's source timestamp.
  It measures the age of the represented data, not network transit time.
  Future source times are counted in `timestamp_future_count` and excluded from
  non-negative age summaries. Missing or unparsable source timestamps remain
  null. Symbol details preserve the first and last raw source timestamp and
  signed `source_receive_delta_ms_*` values. Negative values mean the source
  timestamp is ahead of the local receive clock; timestamps are not adjusted.
  Kiwoom 0B FID 20 supplies `HHMMSS` without a date, so parsing combines it with
  the local receive date and records
  `source_timestamp_date_basis=local_receive_date_for_HHMMSS`. This makes the
  date assumption visible but does not establish clock synchronization or
  network transit delay.
- **`request_rtt_ms`:** HTTP attempt timing from TossClient's measured HTTP
  request interval. Summary mean/max and sample count cover HTTP attempts,
  including failed 429 attempts. Kiwoom WebSocket has no corresponding
  request/response RTT, so its RTT fields are null.
- **Toss retry and wait metrics:** `request_attempt_count` counts actual
  `/api/v1/prices` GET attempts; `retry_count` includes P1's bounded 429
  retries and Benchmark's bounded transient network retries.
  `network_retry_count` and `network_retry_wait_ms` isolate the latter.
  OAuth POST attempts are separate in `oauth_request_attempt_count`.
  `retry_wait_ms` includes measured inter-attempt time after 429 cooldown and
  actual network backoff; it also includes limiter waiting during a 429 retry.
  `rate_limiter_wait_ms` counts only the wait before each logical price call's
  first attempt, so retry limiter waits are not double counted.
  `oauth_limiter_wait_ms` comes from TossClient's AUTH limiter telemetry.
  `cooldown_scheduled_ms` preserves the delay requested by the existing P1
  policy. The shared limiter cannot attribute the exact elapsed wait solely to
  cooldown, so `cooldown_wait_ms` is null with an explanatory status.
  `final_http_status` and `final_http_endpoint` identify the last measured
  HTTP response. `final_error_status` records the cause separately from
  `collection_status=COLLECTION_ABORTED`.
- Toss `AUTH_FAILED`, final `RATE_LIMITED`, `NETWORK_ERROR`, malformed response,
  and other `REQUEST_FAILED` outcomes stop further polling for that provider.
  A final 429 still follows P1 TossClient's existing bounded retry/cooldown
  policy first. Transient connection and timeout errors use at most two
  Benchmark retries with exponential 0.5s/1.0s backoff (2s cap), through the
  same P1 TossClient and shared limiter. Authentication, 429, malformed
  responses, and other request failures are not retried by the Benchmark.
- `first_snapshot_ms` starts at Toss collection start. Kiwoom
  `first_trade_event_ms` starts at provider collection start and includes token,
  connection, login, and registration; `first_quote_after_registration_ms`
  separately starts at registration acknowledgement. `observation_window_elapsed_ms`
  identifies the provider observation period, while `collection_elapsed_ms`
  includes setup. Toss observation begins with the first REST request;
  Kiwoom's begins after registration acknowledgement.
- `collection_elapsed_ms` is the whole collection duration, not the time until
  all symbols first arrived. That completion value is
  `all_snapshots_first_received_ms` for Toss or
  `all_symbols_first_observation_ms` for Kiwoom; it is null if any required
  symbol did not arrive.
- `price_change_count` excludes the first observation. A timestamp-only change
  is recorded separately as `observation_change_count`.

## Cache replay

Live cache writes preserve each quote's `original_received_at` and source
timestamp. Replay records a separate `replay_at` and `cache_age_ms`. The default
TTL is 300 seconds (`--cache-ttl-seconds` changes it). Expired entries have
`status=cache_expired`, are excluded from cache hits, and do not receive live
snapshot/trade metrics. Cache file read time is `cache_read_ms`; API and HTTP
timing fields are null because no request occurred. Cache replay is not a live
provider performance result.

## Tests

```powershell
python -m unittest discover -s provider_benchmark/tests -v
```

Tests cover the legacy scenarios plus mocked TossClient HTTP/OAuth and temporary
limiter storage, empty/malformed responses, RTT and limiter metrics, delayed or
missing Kiwoom acknowledgements, PING handling, auth/429 stop behavior,
transient reconnect backoff, cache TTL/timestamp preservation, timestamp
formats and skew, session validation, secret redaction, and exact symbol-list
ordering. No test calls live APIs or mutates the production limiter database.
