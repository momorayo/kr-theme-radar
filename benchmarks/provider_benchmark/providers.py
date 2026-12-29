from __future__ import annotations

import asyncio
import inspect
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .metrics import RunRecorder, KST, as_kst_iso

KIWOOM_WS_URL = "wss://api.kiwoom.com:10000/api/websocket"
MAX_SYMBOLS_PER_REQUEST = 200


def _records(payload: Any) -> tuple[list[dict[str, Any]], str | None]:
    """Extract only known price arrays; distinguish empty from malformed payloads."""
    if isinstance(payload, list):
        rows = [row for row in payload if isinstance(row, dict)]
        return rows, "malformed_price_rows" if len(rows) != len(payload) else None
    if not isinstance(payload, dict):
        return [], "malformed_price_response"

    for key in ("result", "prices", "items", "data", "quotes"):
        if key not in payload:
            continue
        value = payload[key]
        if isinstance(value, list):
            rows = [row for row in value if isinstance(row, dict)]
            return rows, "malformed_price_rows" if len(rows) != len(value) else None
        if isinstance(value, dict):
            rows, error = _records(value)
            if error is None or rows:
                return rows, error

    for value in payload.values():
        if isinstance(value, dict):
            rows, error = _records(value)
            if rows or error is None:
                return rows, error
    return [], "malformed_price_response"


def _symbol(row: dict[str, Any]) -> str:
    raw = str(
        row.get("symbol") or row.get("stockCode") or row.get("stk_cd")
        or row.get("code") or ""
    ).strip()
    return raw.zfill(6) if raw.isdigit() else raw.upper()


def _client_metrics(client: Any, start_index: int) -> list[dict[str, Any]]:
    metrics = getattr(client, "request_metrics", [])
    return [item for item in metrics[start_index:] if isinstance(item, dict)]


def _metric_number(metric: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        try:
            value = float(metric.get(key))
            if value >= 0:
                return value
        except (TypeError, ValueError):
            continue
    return None


def _classify_toss_failure(
    exc: BaseException,
    request_metrics: list[dict[str, Any]],
    token_metrics: list[dict[str, Any]],
) -> tuple[str, str, int | None, str | None]:
    request_metric = request_metrics[-1] if request_metrics else {}
    token_metric = token_metrics[-1] if token_metrics else {}
    refresh_fetch = token_metric.get("refresh_fetch", {})
    if not isinstance(refresh_fetch, dict):
        refresh_fetch = {}

    oauth_failed = token_metric.get("source") == "oauth_error"
    endpoint = "oauth" if oauth_failed else "prices"
    phase = "oauth" if oauth_failed else str(request_metric.get("failure_phase") or "prices")
    status = request_metric.get("final_http_status")
    if oauth_failed:
        status = refresh_fetch.get("http_status_code", status)
    if status is None:
        status = _exception_status(exc)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None

    if status == 429:
        return "RATE_LIMITED", phase, status, endpoint
    if (status in (401, 403) or refresh_fetch.get("oauth_token_missing")
            or (oauth_failed and status == 400 and refresh_fetch.get("oauth_error_response"))):
        return "AUTH_FAILED", phase, status, endpoint

    error_type = str(
        token_metric.get("error_type") if oauth_failed
        else request_metric.get("error_type") or type(exc).__name__
    ).casefold()
    if any(word in error_type for word in ("connection", "timeout", "network", "tempor")):
        return "NETWORK_ERROR", phase, status, endpoint
    return "REQUEST_FAILED", phase, status, endpoint


class TossRestProvider:
    """Repeated Toss /prices snapshot polling through the injected TossClient."""

    name = "toss_rest"

    def __init__(self, client: Any, *, clock: Callable[[], float] = time.perf_counter,
                 wall_clock: Callable[[], datetime] = lambda: datetime.now(KST),
                 sleeper: Callable[[float], None] = time.sleep,
                 max_network_retries: int = 2,
                 network_backoff_initial_seconds: float = 0.5,
                 network_backoff_max_seconds: float = 2.0):
        self.client = client
        self.clock = clock
        self.wall_clock = wall_clock
        self.sleeper = sleeper
        self.max_network_retries = max(0, int(max_network_retries))
        self.network_backoff_initial_seconds = max(0.0, float(network_backoff_initial_seconds))
        self.network_backoff_max_seconds = max(
            self.network_backoff_initial_seconds, float(network_backoff_max_seconds),
        )

    async def collect(self, symbols: tuple[str, ...], *, scope: str, session_type: str,
                      duration_seconds: float, poll_interval_seconds: float) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._collect_sync, symbols, scope, session_type,
            duration_seconds, poll_interval_seconds,
        )

    def _collect_sync(self, symbols: tuple[str, ...], scope: str, session_type: str,
                      duration_seconds: float, poll_interval_seconds: float) -> dict[str, Any]:
        if not symbols or len(symbols) > MAX_SYMBOLS_PER_REQUEST:
            raise ValueError("Toss 벤치마크 요청은 1~200종목이어야 합니다.")
        started_mono = self.clock()
        started_wall = self.wall_clock()
        token_metric_source = getattr(self.client, "token_metrics", None)
        token_metrics_available = isinstance(token_metric_source, list)
        token_metrics_start = len(token_metric_source) if token_metrics_available else 0
        request_metric_source = getattr(self.client, "request_metrics", None)
        request_metrics_available = isinstance(request_metric_source, list)
        recorder = RunRecorder(self.name, symbols, started_wall)
        counters: dict[str, Any] = {
            "api_call_count": 0,
            "api_error_count": 0,
            "failed_request_count": 0,
            "auth_failure_count": 0,
            "empty_response_count": 0,
            "malformed_response_count": 0,
            "malformed_quote_row_count": 0,
            "unexpected_symbol_count": 0,
            "invalid_price_count": 0,
            "rate_limit_count": 0,
            "connection_failure_count": 0,
            "actual_api_client_ms": 0.0,
            "http_elapsed_ms": 0.0,
            "request_attempt_count": 0 if request_metrics_available else None,
            "retry_count": 0 if request_metrics_available else None,
            "retry_wait_ms": 0.0 if request_metrics_available else None,
            "network_retry_count": 0,
            "network_retry_wait_ms": 0.0,
            "rate_limiter_wait_ms": 0.0 if request_metrics_available else None,
            "oauth_limiter_wait_ms": 0.0 if token_metrics_available else None,
            "oauth_request_attempt_count": 0 if token_metrics_available else None,
            "cooldown_wait_ms": None,
            "cooldown_wait_status": "not_separately_measurable_from_shared_limiter",
            "cooldown_scheduled_ms": 0.0 if request_metrics_available else None,
            "token_call_ms": 0.0,
            "cache_mode": "bypass",
            "run_mode": "live",
        }
        retry_wait_measurement_complete = request_metrics_available
        oauth_wait_measurement_complete = token_metrics_available
        request_rtts: list[float] = []
        errors: list[dict[str, Any]] = []
        terminal_error: str | None = None
        final_http_status: int | None = None
        final_http_endpoint: str | None = None
        retry_after_seconds: float | None = None
        deadline = started_mono + max(0.0, duration_seconds)
        first_cycle = True

        while first_cycle or self.clock() < deadline:
            first_cycle = False
            for offset in range(0, len(symbols), MAX_SYMBOLS_PER_REQUEST):
                batch = symbols[offset:offset + MAX_SYMBOLS_PER_REQUEST]
                request_source = getattr(self.client, "request_metrics", None)
                token_source = getattr(self.client, "token_metrics", None)
                metrics_before = len(request_source) if isinstance(request_source, list) else 0
                token_metrics_before = len(token_source) if isinstance(token_source, list) else 0
                call_started = self.clock()
                request_error: Exception | None = None
                payload_error: str | None = None
                network_retries_for_batch = 0
                while True:
                    request_source = getattr(self.client, "request_metrics", None)
                    token_source = getattr(self.client, "token_metrics", None)
                    attempt_metrics_before = len(request_source) if isinstance(request_source, list) else 0
                    attempt_tokens_before = len(token_source) if isinstance(token_source, list) else 0
                    try:
                        payload = self.client.prices(list(batch))
                        response_received_at = self.wall_clock()
                        rows, payload_error = _records(payload)
                        if payload_error in {"malformed_price_response", "malformed_price_rows"}:
                            counters["api_error_count"] += 1
                            counters["failed_request_count"] += 1
                            counters["malformed_response_count"] += 1
                        elif not rows:
                            counters["empty_response_count"] += 1
                        call_finished = self.clock()
                        request_error = None
                        break
                    except Exception as exc:  # Do not expose exception text or provider response bodies.
                        rows = []
                        request_error = exc
                        response_received_at = self.wall_clock()
                        call_finished = self.clock()
                        failed_metrics = _client_metrics(self.client, attempt_metrics_before)
                        current_tokens = getattr(self.client, "token_metrics", None)
                        failed_tokens = (
                            [item for item in current_tokens[attempt_tokens_before:] if isinstance(item, dict)]
                            if isinstance(current_tokens, list) else []
                        )
                        category, _, _, _ = _classify_toss_failure(
                            exc, failed_metrics, failed_tokens,
                        )
                        if category == "NETWORK_ERROR":
                            counters["api_error_count"] += 1
                            counters["failed_request_count"] += 1
                            counters["connection_failure_count"] += 1
                        if (category != "NETWORK_ERROR"
                                or network_retries_for_batch >= self.max_network_retries):
                            break
                        network_retries_for_batch += 1
                        counters["network_retry_count"] += 1
                        delay = min(
                            self.network_backoff_initial_seconds * (2 ** (network_retries_for_batch - 1)),
                            self.network_backoff_max_seconds,
                        )
                        wait_started = self.clock()
                        if delay > 0:
                            self.sleeper(delay)
                        actual_wait_ms = max(0.0, self.clock() - wait_started) * 1000
                        counters["network_retry_wait_ms"] += actual_wait_ms
                        if counters["retry_count"] is not None:
                            counters["retry_count"] += 1
                        if counters["retry_wait_ms"] is not None:
                            counters["retry_wait_ms"] += actual_wait_ms

                metrics = _client_metrics(self.client, metrics_before)
                token_source = getattr(self.client, "token_metrics", None)
                call_token_metrics = (
                    [item for item in token_source[token_metrics_before:] if isinstance(item, dict)]
                    if isinstance(token_source, list) else []
                )
                if not isinstance(getattr(self.client, "request_metrics", None), list):
                    request_metrics_available = False
                if not isinstance(getattr(self.client, "token_metrics", None), list):
                    token_metrics_available = False
                logical_rtt_ms: float | None = None
                if metrics:
                    counters["api_call_count"] += len(metrics)
                    for metric in metrics:
                        counters["actual_api_client_ms"] += 1000 * (
                            _metric_number(metric, "client_total_seconds", "total_seconds") or 0
                        )
                        counters["http_elapsed_ms"] += 1000 * (
                            _metric_number(metric, "http_elapsed_seconds") or 0
                        )
                        attempts = metric.get("attempt_details", [])
                        attempts = attempts if isinstance(attempts, list) else []
                        attempt_count = metric.get("request_attempt_count")
                        if attempt_count is None:
                            attempt_count = len(attempts) if attempts else metric.get("attempts")
                        try:
                            attempt_count = int(attempt_count) if attempt_count is not None else None
                        except (TypeError, ValueError):
                            attempt_count = None
                        if attempt_count is None:
                            request_metrics_available = False
                            retry_wait_measurement_complete = False
                        else:
                            counters["request_attempt_count"] = (
                                (counters["request_attempt_count"] or 0) + attempt_count
                            )
                            counters["retry_count"] = (
                                (counters["retry_count"] or 0) + max(0, attempt_count - 1)
                            )
                            if attempts:
                                first_wait = _metric_number(
                                    attempts[0], "limiter_reported_wait_seconds"
                                )
                                if first_wait is not None:
                                    counters["rate_limiter_wait_ms"] = (
                                        (counters["rate_limiter_wait_ms"] or 0.0) + first_wait * 1000
                                    )
                        retries = metric.get("retries", [])
                        retries = retries if isinstance(retries, list) else []
                        retry_count_in_metric = max(0, (attempt_count or 0) - 1)
                        if retry_count_in_metric and len(retries) < retry_count_in_metric:
                            retry_wait_measurement_complete = False
                        for retry in retries:
                            if not isinstance(retry, dict):
                                retry_wait_measurement_complete = False
                                continue
                            scheduled = _metric_number(retry, "wait_seconds")
                            if scheduled is not None:
                                counters["cooldown_scheduled_ms"] = (
                                    (counters["cooldown_scheduled_ms"] or 0.0) + scheduled * 1000
                                )
                            actual_retry_wait = _metric_number(retry, "actual_wait_seconds")
                            if actual_retry_wait is None:
                                retry_wait_measurement_complete = False
                            else:
                                counters["retry_wait_ms"] = (
                                    (counters["retry_wait_ms"] or 0.0) + actual_retry_wait * 1000
                                )
                        last_successful_http: float | None = None
                        for attempt in attempts:
                            if not isinstance(attempt, dict):
                                continue
                            token_seconds = _metric_number(attempt, "token_call_seconds")
                            counters["token_call_ms"] += 1000 * (token_seconds or 0)
                            status_code = int(attempt.get("status_code") or 0)
                            if status_code == 429:
                                counters["rate_limit_count"] += 1
                            http_seconds = _metric_number(attempt, "http_seconds")
                            if http_seconds is not None:
                                request_rtts.append(http_seconds * 1000)
                                if status_code < 400:
                                    last_successful_http = http_seconds * 1000
                        if not attempts and int(metric.get("status_code") or 0) == 429:
                            counters["rate_limit_count"] += 1
                        if last_successful_http is not None:
                            logical_rtt_ms = last_successful_http
                        if metric.get("final_http_status") is not None:
                            try:
                                final_http_status = int(metric["final_http_status"])
                            except (TypeError, ValueError):
                                pass
                        elif attempts and attempts[-1].get("status_code") is not None:
                            try:
                                final_http_status = int(attempts[-1]["status_code"])
                            except (TypeError, ValueError):
                                pass
                        if attempt_count:
                            final_http_endpoint = "prices"
                        if attempts:
                            retry_after_seconds = _metric_number(
                                attempts[-1], "retry_after_seconds"
                            )
                else:
                    counters["api_call_count"] += 1
                    counters["actual_api_client_ms"] += max(
                        0.0, call_finished - call_started
                    ) * 1000
                    if request_metrics_available:
                        request_metrics_available = False
                        retry_wait_measurement_complete = False

                for token_metric in call_token_metrics:
                    source = token_metric.get("source")
                    refresh = token_metric.get("refresh_fetch", {})
                    if source in {"instance_cache", "shared_token_store"}:
                        continue
                    if not isinstance(refresh, dict):
                        oauth_wait_measurement_complete = False
                        continue
                    oauth_attempts = refresh.get("oauth_request_attempt_count")
                    if oauth_attempts is None:
                        oauth_wait_measurement_complete = False
                    else:
                        counters["oauth_request_attempt_count"] = (
                            (counters["oauth_request_attempt_count"] or 0) + int(oauth_attempts)
                        )
                    oauth_wait = _metric_number(refresh, "limiter_wait_seconds")
                    if oauth_wait is None:
                        oauth_wait_measurement_complete = False
                    else:
                        counters["oauth_limiter_wait_ms"] = (
                            (counters["oauth_limiter_wait_ms"] or 0.0) + oauth_wait * 1000
                        )

                if request_error is not None:
                    category, phase, status, endpoint = _classify_toss_failure(
                        request_error, metrics, call_token_metrics,
                    )
                    if category != "NETWORK_ERROR":
                        counters["api_error_count"] += 1
                        counters["failed_request_count"] += 1
                    terminal_error = category
                    final_http_status = status if status is not None else final_http_status
                    final_http_endpoint = endpoint
                    counters["auth_failure_count"] += int(category == "AUTH_FAILED")
                    counters["rate_limit_count"] += int(
                        category == "RATE_LIMITED"
                        and not any(
                            isinstance(attempt, dict) and int(attempt.get("status_code") or 0) == 429
                            for metric in metrics
                            for attempt in metric.get("attempt_details", [])
                            if isinstance(metric.get("attempt_details", []), list)
                        )
                    )
                    errors.append({
                        "category": category, "phase": phase,
                        "http_status": status,
                    })
                elif payload_error in {"malformed_price_response", "malformed_price_rows"}:
                    terminal_error = "REQUEST_FAILED"
                    errors.append({
                        "category": terminal_error, "phase": "response_validation",
                        "detail_category": payload_error,
                    })

                for row in rows:
                    code = _symbol(row)
                    if not code:
                        counters["malformed_quote_row_count"] += 1
                        continue
                    if code not in batch:
                        counters["unexpected_symbol_count"] += 1
                        continue
                    price = row.get("lastPrice")
                    if price is None:
                        price = row.get("price", row.get("cur_prc"))
                    if price in (None, ""):
                        counters["malformed_quote_row_count"] += 1
                    source_ts = row.get("timestamp")
                    if source_ts in (None, ""):
                        source_ts = row.get("time", row.get("sourceTimestamp"))
                    accepted = recorder.record(
                        code, price, source_ts,
                        received_at=response_received_at,
                        elapsed_ms=(call_finished - started_mono) * 1000,
                        request_rtt_ms=logical_rtt_ms,
                    )
                    if not accepted:
                        counters["invalid_price_count"] += 1

                if terminal_error:
                    break

            if terminal_error:
                break

            now = self.clock()
            if now >= deadline:
                break
            self.sleeper(min(max(0.01, poll_interval_seconds), deadline - now))

        token_source = getattr(self.client, "token_metrics", None)
        token_metrics = (
            [item for item in token_source[token_metrics_start:] if isinstance(item, dict)]
            if isinstance(token_source, list) else []
        )
        if token_metrics and isinstance(token_metrics[-1], dict):
            counters["oauth_token_cache_source"] = token_metrics[-1].get("source", "unknown")
            counters["oauth_token_lookup_ms"] = round(1000 * sum(
                _metric_number(item, "total_seconds") or 0
                for item in token_metrics if isinstance(item, dict)
            ), 3)
        if not request_metrics_available:
            counters["request_attempt_count"] = None
            counters["retry_count"] = None
            counters["rate_limiter_wait_ms"] = None
        if not retry_wait_measurement_complete:
            counters["retry_wait_ms"] = None
        if not token_metrics_available or not oauth_wait_measurement_complete:
            counters["oauth_limiter_wait_ms"] = None
            counters["oauth_request_attempt_count"] = None

        result = recorder.summary((self.clock() - started_mono) * 1000)
        result.update(counters)
        request_rtt_avg = round(sum(request_rtts) / len(request_rtts), 3) if request_rtts else None
        result.update({
            "scope": scope,
            "session_type": session_type,
            "provider_metric_type": "rest_price_snapshot",
            "snapshot_count": result["observed_symbol_count"],
            "snapshot_coverage_pct": round(
                result["observed_symbol_count"] / len(symbols) * 100, 2
            ),
            "snapshot_observation_count": result["observation_count"],
            "first_snapshot_ms": result["first_valid_observation_ms"],
            "all_snapshots_first_received_ms": result["all_symbols_first_observation_ms"],
            "missing_snapshot_count": result["missing_observation_symbol_count"],
            "observation_window_elapsed_ms": result["collection_elapsed_ms"],
            "request_rtt_sample_count": len(request_rtts),
            "request_rtt_ms_avg": request_rtt_avg,
            "request_rtt_ms_max": round(max(request_rtts), 3) if request_rtts else None,
            "request_rtt_ms_samples": [round(value, 3) for value in request_rtts],
            "first_valid_quote_ms": result["first_valid_observation_ms"],
            "all_symbols_first_valid_ms": result["all_symbols_first_observation_ms"],
            "complete_collection_ms": result["all_symbols_first_observation_ms"],
            "errors": errors,
            "collection_status": "COLLECTION_ABORTED" if terminal_error else "COMPLETED",
            "termination_reason": "terminal_error" if terminal_error else "duration_elapsed",
            "final_error_status": terminal_error,
            "final_http_status": final_http_status,
            "final_http_endpoint": final_http_endpoint,
            "retry_after_seconds": retry_after_seconds,
            "login_success": None,
            "registration_accepted": None,
            "registration_requested_symbol_count": None,
            "registration_accepted_symbol_count": None,
            "connection_attempt_count": None,
            "connection_drop_count": 0,
            "reconnect_count": 0,
            "request_rtt_ms": request_rtt_avg,
        })
        for row in result["symbols"]:
            if row["observation_count"] > 0:
                row["no_data_reason"] = None
            elif terminal_error:
                row["no_data_reason"] = terminal_error
            elif counters["malformed_response_count"]:
                row["no_data_reason"] = "malformed_api_response"
            elif counters["api_error_count"]:
                row["no_data_reason"] = "api_request_failed"
            elif counters["empty_response_count"]:
                row["no_data_reason"] = "empty_api_response"
            elif counters["malformed_quote_row_count"]:
                row["no_data_reason"] = "malformed_quote_row"
            else:
                row["no_data_reason"] = "price_snapshot_not_received"
        return result


class _ProtocolFailure(RuntimeError):
    def __init__(self, category: str, phase: str, *, retryable: bool = False,
                 rate_limited: bool = False, auth_failure: bool = False):
        super().__init__(category)
        self.category = category
        self.phase = phase
        self.retryable = retryable
        self.rate_limited = rate_limited
        self.auth_failure = auth_failure


def _decode_message(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def _is_rate_limit_response(message: dict[str, Any]) -> bool:
    code = str(message.get("return_code", "")).casefold()
    note = str(message.get("return_msg", "")).casefold()
    return any(token in code or token in note for token in (
        "429", "rate", "limit", "throttle", "제한", "과부하", "초과",
    ))


def _is_auth_response(message: dict[str, Any]) -> bool:
    code = str(message.get("return_code", "")).casefold()
    note = str(message.get("return_msg", "")).casefold()
    return any(token in code or token in note for token in (
        "401", "403", "auth", "token", "인증", "만료", "권한",
    ))


def _kiwoom_quotes(message: dict[str, Any], requested: set[str]) -> list[tuple[str, Any, Any]]:
    if message.get("trnm") != "REAL":
        return []
    found: list[tuple[str, Any, Any]] = []
    data = message.get("data")
    if not isinstance(data, list):
        return found
    for item in data:
        if not isinstance(item, dict) or item.get("type") != "0B":
            continue
        raw = str(item.get("item") or "").strip()
        code = raw.zfill(6) if raw.isdigit() else raw.upper()
        if code not in requested:
            continue
        values = item.get("values")
        if not isinstance(values, dict):
            values = {}
        price = values.get("10")
        # A matching 0B frame is a received trade event even when its required
        # price field is absent; the caller counts it as an invalid-price event.
        found.append((code, price, values.get("20")))
    return found


def _exception_status(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _classify_exception(exc: BaseException, *, phase: str, was_registered: bool) -> _ProtocolFailure:
    status = _exception_status(exc)
    name = type(exc).__name__.casefold()
    if status == 429:
        return _ProtocolFailure("rate_limited", phase, rate_limited=True)
    if status in (401, 403):
        return _ProtocolFailure("authentication_failed", phase, auth_failure=True)
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, OSError)) or any(
        word in name for word in ("connection", "closed", "timeout", "network", "tempor")
    ):
        return _ProtocolFailure(
            "connection_dropped" if was_registered else "connection_failed",
            phase, retryable=True,
        )
    return _ProtocolFailure("protocol_or_unexpected_error", phase)


class KiwoomWebSocketProvider:
    """Read-only Kiwoom 0B stream with explicit handshake and bounded retries."""

    name = "kiwoom_ws_0b"

    def __init__(self, token_provider: Callable[[], str], connector: Any, *,
                 url: str = KIWOOM_WS_URL, max_reconnects: int = 2,
                 handshake_timeout_seconds: float = 20.0,
                 backoff_initial_seconds: float = 0.5,
                 backoff_max_seconds: float = 8.0,
                 clock: Callable[[], float] = time.perf_counter,
                 wall_clock: Callable[[], datetime] = lambda: datetime.now(KST),
                 sleeper: Callable[[float], Any] = asyncio.sleep):
        self.token_provider = token_provider
        self.connector = connector
        self.url = url
        self.max_reconnects = max(0, int(max_reconnects))
        self.handshake_timeout_seconds = max(0.1, float(handshake_timeout_seconds))
        self.backoff_initial_seconds = max(0.0, float(backoff_initial_seconds))
        self.backoff_max_seconds = max(self.backoff_initial_seconds, float(backoff_max_seconds))
        self.clock = clock
        self.wall_clock = wall_clock
        self.sleeper = sleeper

    async def collect(self, symbols: tuple[str, ...], *, scope: str, session_type: str,
                      duration_seconds: float, poll_interval_seconds: float) -> dict[str, Any]:
        if not symbols or len(symbols) > MAX_SYMBOLS_PER_REQUEST:
            raise ValueError("Kiwoom 0B 등록 입력은 1~200종목이어야 합니다.")
        started_mono = self.clock()
        started_wall = self.wall_clock()
        recorder = RunRecorder(self.name, symbols, started_wall)
        counters: dict[str, Any] = {
            "login_success": False,
            "login_failure_count": 0,
            "registration_accepted": False,
            "registration_attempt_count": 0,
            "registration_group_requested_count": 0,
            "registration_group_accepted_count": 0,
            "registration_failure_count": 0,
            "registration_request_to_ack_ms": None,
            "last_registration_request_to_ack_ms": None,
            "time_to_registration_ms": None,
            "api_call_count": None,
            "api_error_count": 0,
            "failed_request_count": 0,
            "rate_limit_count": 0,
            "auth_failure_count": 0,
            "connection_failure_count": 0,
            "connection_drop_count": 0,
            "connection_attempt_count": 0,
            "reconnect_count": 0,
            "retry_count": 0,
            "retry_wait_ms": 0.0,
            "retry_waits_ms": [],
            "actual_api_client_ms": None,
            "http_elapsed_ms": None,
            "rate_limiter_wait_ms": None,
            "cache_mode": "bypass",
            "run_mode": "live",
        }
        errors: list[dict[str, Any]] = []

        auth_started = self.clock()
        try:
            token = (await self.token_provider() if inspect.iscoroutinefunction(self.token_provider)
                     else await asyncio.to_thread(self.token_provider))
        except Exception as exc:
            classified = _classify_exception(exc, phase="token", was_registered=False)
            counters["api_error_count"] += 1
            counters["failed_request_count"] += 1
            if classified.rate_limited:
                counters["rate_limit_count"] += 1
            if classified.auth_failure:
                counters["auth_failure_count"] += 1
            errors.append({"category": classified.category, "phase": "token"})
            token = ""
        counters["token_acquisition_ms"] = round((self.clock() - auth_started) * 1000, 3)

        first_registration_mono: float | None = None
        stream_deadline: float | None = None
        observation_window_elapsed_ms: float | None = None
        first_trade_event_ms: float | None = None
        trade_event_count = 0
        invalid_trade_price_event_count = 0
        malformed_real_frame_count = 0
        malformed_real_event_count = 0
        trade_event_symbol_counts: dict[str, int] = {}
        requested = set(symbols)
        attempt_number = 0
        terminal_category: str | None = None

        while token and attempt_number <= self.max_reconnects:
            if stream_deadline is not None and self.clock() >= stream_deadline:
                break
            attempt_number += 1
            counters["connection_attempt_count"] += 1
            was_registered = False
            reg_sent_mono: float | None = None
            failure: _ProtocolFailure | None = None

            try:
                async with self.connector(
                    self.url, open_timeout=15, close_timeout=5,
                    ping_interval=20, ping_timeout=20,
                ) as ws:
                    await ws.send(json.dumps({"trnm": "LOGIN", "token": token}, ensure_ascii=False))
                    handshake_deadline = self.clock() + self.handshake_timeout_seconds
                    if stream_deadline is not None:
                        handshake_deadline = min(handshake_deadline, stream_deadline)
                    while not was_registered and self.clock() < handshake_deadline:
                        remaining = handshake_deadline - self.clock()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=min(2.0, remaining))
                        except asyncio.TimeoutError:
                            # A short recv timeout is a normal poll interval; keep waiting
                            # until the absolute LOGIN/REG deadline.
                            continue
                        message = _decode_message(raw)
                        trnm = message.get("trnm")
                        if trnm == "PING":
                            await ws.send(json.dumps(message, ensure_ascii=False))
                        elif trnm == "LOGIN":
                            if str(message.get("return_code")) != "0":
                                rate_limited = _is_rate_limit_response(message)
                                auth_failure = _is_auth_response(message)
                                counters["login_failure_count"] += 1
                                raise _ProtocolFailure(
                                    "rate_limited" if rate_limited else
                                    "authentication_failed" if auth_failure else "login_rejected",
                                    "login", rate_limited=rate_limited,
                                    auth_failure=auth_failure,
                                )
                            counters["login_success"] = True
                            counters["registration_attempt_count"] += 1
                            counters["registration_group_requested_count"] += 1
                            reg_sent_mono = self.clock()
                            await ws.send(json.dumps({
                                "trnm": "REG", "grp_no": "1", "refresh": "1",
                                "data": [{"item": list(symbols), "type": ["0B"]}],
                            }, ensure_ascii=False))
                        elif trnm == "REG":
                            if str(message.get("return_code")) != "0":
                                rate_limited = _is_rate_limit_response(message)
                                auth_failure = _is_auth_response(message)
                                counters["registration_failure_count"] += 1
                                raise _ProtocolFailure(
                                    "rate_limited" if rate_limited else
                                    "authentication_failed" if auth_failure else "registration_rejected",
                                    "registration", rate_limited=rate_limited,
                                    auth_failure=auth_failure,
                                )
                            ack_mono = self.clock()
                            counters["registration_accepted"] = True
                            counters["registration_group_accepted_count"] += 1
                            ack_latency = round(
                                (ack_mono - reg_sent_mono) * 1000, 3
                            ) if reg_sent_mono is not None else None
                            if first_registration_mono is None:
                                first_registration_mono = ack_mono
                                counters["registration_request_to_ack_ms"] = ack_latency
                                counters["time_to_registration_ms"] = round(
                                    (ack_mono - started_mono) * 1000, 3
                                )
                                stream_deadline = ack_mono + max(0.0, duration_seconds)
                            else:
                                counters["last_registration_request_to_ack_ms"] = ack_latency
                            was_registered = True

                    if (not was_registered and stream_deadline is not None
                            and self.clock() >= stream_deadline):
                        # The measurement window already elapsed during a reconnect handshake.
                        break
                    if not was_registered:
                        phase = "registration" if reg_sent_mono is not None else "login"
                        counters["registration_failure_count"] += int(reg_sent_mono is not None)
                        counters["login_failure_count"] += int(reg_sent_mono is None)
                        raise _ProtocolFailure(
                            "handshake_timeout", phase, retryable=True
                        )

                    while stream_deadline is not None and self.clock() < stream_deadline:
                        remaining = stream_deadline - self.clock()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=min(1.0, remaining))
                        except asyncio.TimeoutError:
                            continue
                        receive_mono = self.clock()
                        if receive_mono >= stream_deadline:
                            break
                        message = _decode_message(raw)
                        if message.get("trnm") == "PING":
                            await ws.send(json.dumps(message, ensure_ascii=False))
                            continue
                        if message.get("trnm") == "REAL":
                            frame_data = message.get("data")
                            if not isinstance(frame_data, list):
                                malformed_real_frame_count += 1
                                errors.append({
                                    "category": "malformed_real_frame",
                                    "phase": "stream",
                                })
                                continue
                            malformed_events = sum(
                                1 for item in frame_data
                                if not isinstance(item, dict)
                                or (item.get("type") == "0B" and not str(item.get("item") or "").strip())
                            )
                            malformed_real_event_count += malformed_events
                            if malformed_events:
                                errors.append({
                                    "category": "malformed_real_event",
                                    "phase": "stream",
                                    "count": malformed_events,
                                })
                        received_at = self.wall_clock()
                        quotes = _kiwoom_quotes(message, requested)
                        if quotes and first_trade_event_ms is None:
                            first_trade_event_ms = round(
                                max(0.0, (receive_mono - started_mono) * 1000), 3
                            )
                        for code, price, trade_time in quotes:
                            trade_event_count += 1
                            trade_event_symbol_counts[code] = trade_event_symbol_counts.get(code, 0) + 1
                            accepted = recorder.record(
                                code, price, trade_time,
                                received_at=received_at,
                                elapsed_ms=(receive_mono - started_mono) * 1000,
                                after_registration_ms=(receive_mono - first_registration_mono) * 1000
                                if first_registration_mono is not None else None,
                                timestamp_kind="kiwoom",
                            )
                            if not accepted:
                                invalid_trade_price_event_count += 1
                    # A normal completion at the measurement deadline is not a drop.
                    break
            except _ProtocolFailure as exc:
                failure = exc
            except Exception as exc:
                failure = _classify_exception(
                    exc, phase="stream" if was_registered else "connection",
                    was_registered=was_registered,
                )

            if failure is None:
                break
            terminal_category = failure.category
            counters["api_error_count"] += 1
            counters["failed_request_count"] += 1
            if failure.rate_limited:
                counters["rate_limit_count"] += 1
            if failure.auth_failure:
                counters["auth_failure_count"] += 1
            if was_registered and failure.category == "connection_dropped":
                counters["connection_drop_count"] += 1
            elif failure.retryable:
                counters["connection_failure_count"] += 1
            errors.append({"category": failure.category, "phase": failure.phase})

            # Never retry throttling, authentication failures, or explicit LOGIN/REG rejection.
            if (not failure.retryable or failure.rate_limited or failure.auth_failure
                    or attempt_number > self.max_reconnects):
                break
            if stream_deadline is not None and self.clock() >= stream_deadline:
                break
            counters["retry_count"] += 1
            counters["reconnect_count"] += 1
            delay = min(
                self.backoff_initial_seconds * (2 ** (counters["retry_count"] - 1)),
                self.backoff_max_seconds,
            )
            if stream_deadline is not None:
                delay = min(delay, max(0.0, stream_deadline - self.clock()))
            counters["retry_waits_ms"].append(round(delay * 1000, 3))
            counters["retry_wait_ms"] += delay * 1000
            if delay > 0:
                await self.sleeper(delay)

        if first_registration_mono is not None and stream_deadline is not None:
            observation_window_elapsed_ms = round(max(
                0.0, min(self.clock(), stream_deadline) - first_registration_mono
            ) * 1000, 3)
        result = recorder.summary((self.clock() - started_mono) * 1000)
        trade_event_received_symbol_count = len(trade_event_symbol_counts)
        valid_trade_price_symbol_count = sum(
            1 for row in result["symbols"] if row["observation_count"] > 0
        )
        result.update(counters)
        result.update({
            "scope": scope,
            "session_type": session_type,
            "provider_metric_type": "websocket_trade_event",
            "registration_group_requested_count": counters["registration_group_requested_count"],
            "registration_group_accepted_count": counters["registration_group_accepted_count"],
            "registration_requested_symbol_count": (
                len(symbols) if counters["registration_attempt_count"] else 0
            ),
            "registration_accepted_symbol_count": None,
            "registration_acceptance_granularity": "group_ack",
            "trade_event_received_symbol_count": trade_event_received_symbol_count,
            "trade_event_symbol_count": trade_event_received_symbol_count,
            "trade_event_count": trade_event_count,
            "valid_trade_price_event_count": result["observation_count"],
            "valid_trade_price_symbol_count": valid_trade_price_symbol_count,
            "invalid_trade_price_event_count": invalid_trade_price_event_count,
            "valid_trade_price_symbol_coverage_pct": round(
                valid_trade_price_symbol_count / len(symbols) * 100, 2
            ),
            "trade_event_symbol_coverage_pct": round(
                trade_event_received_symbol_count / len(symbols) * 100, 2
            ),
            "first_trade_event_ms": first_trade_event_ms,
            "trade_event_observation_started": first_registration_mono is not None,
            "no_trade_event_symbol_count": (
                len(symbols) - trade_event_received_symbol_count
                if first_registration_mono is not None else None
            ),
            "missing_trade_event_symbol_count": (
                len(symbols) - trade_event_received_symbol_count
                if first_registration_mono is not None else None
            ),
            "malformed_real_frame_count": malformed_real_frame_count,
            "malformed_real_event_count": malformed_real_event_count,
            "observation_window_elapsed_ms": observation_window_elapsed_ms,
            "first_quote_after_registration_ms": min(
                (row["first_after_registration_ms"] for row in result["symbols"]
                 if row["first_after_registration_ms"] is not None),
                default=None,
            ),
            "first_valid_quote_ms": result["first_valid_observation_ms"],
            "all_symbols_first_valid_ms": result["all_symbols_first_observation_ms"],
            "complete_collection_ms": result["all_symbols_first_observation_ms"],
            "request_rtt_ms": None,
            "request_rtt_ms_avg": None,
            "request_rtt_ms_max": None,
            "request_rtt_sample_count": 0,
            "errors": errors,
            "terminal_failure_category": terminal_category,
            "snapshot_count": None,
            "snapshot_coverage_pct": None,
            "snapshot_observation_count": None,
        })

        for row in result["symbols"]:
            row["trade_event_count"] = trade_event_symbol_counts.get(row["symbol"], 0)
            row["trade_event_received"] = row["symbol"] in trade_event_symbol_counts
            row["valid_trade_price_event_count"] = row["observation_count"]
            row["valid_trade_price_received"] = row["observation_count"] > 0
            row["registration_symbol_acceptance_status"] = (
                "individual_ack_unavailable"
                if counters["registration_group_requested_count"] else "not_requested"
            )
            if row["observation_count"] > 0:
                row["no_data_reason"] = None
            elif row["symbol"] in trade_event_symbol_counts:
                row["no_data_reason"] = "trade_event_without_valid_price"
            elif not counters["login_success"]:
                row["no_data_reason"] = terminal_category or "login_not_completed"
            elif not counters["registration_accepted"]:
                row["no_data_reason"] = terminal_category or "registration_not_accepted"
            elif terminal_category:
                row["no_data_reason"] = terminal_category
            elif malformed_real_frame_count:
                row["no_data_reason"] = "malformed_real_frame_observed"
            elif malformed_real_event_count:
                row["no_data_reason"] = "malformed_real_event_observed"
            elif counters["connection_drop_count"]:
                row["no_data_reason"] = "connection_interrupted_before_trade"
            else:
                row["no_data_reason"] = "no_trade_event_in_window"
        return result


def load_live_adapters(root: str | Path, *, max_reconnects: int = 2) -> tuple[TossRestProvider, KiwoomWebSocketProvider]:
    """Import live clients only for the explicitly confirmed CLI live mode."""
    import sys

    repo = Path(root).resolve()
    p1_scripts = str(repo / "project1" / "scripts")
    if p1_scripts not in sys.path:
        sys.path.insert(0, p1_scripts)
    from toss_client import TossClient

    kiwoom_scripts = str(repo / "kiwoom_ws_quote_test")
    if kiwoom_scripts not in sys.path:
        sys.path.insert(0, kiwoom_scripts)
    from test_kiwoom_ws_quotes import get_token
    import websockets

    return (
        TossRestProvider(TossClient()),
        KiwoomWebSocketProvider(get_token, websockets.connect, max_reconnects=max_reconnects),
    )
