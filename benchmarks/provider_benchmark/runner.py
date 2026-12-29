from __future__ import annotations

import csv
import json
import os
import re
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from .universe import Universe, SUPPORTED_SCOPES, symbol_hash
from .session import validate_session_label

KST = timezone(timedelta(hours=9), name="KST")
SUMMARY_FIELDS = (
    "round_id", "provider", "provider_metric_type", "provider_started_at",
    "session_type", "market_state", "scope", "run_mode", "requested_symbol_count",
    "snapshot_count", "snapshot_coverage_pct", "snapshot_observation_count",
    "first_snapshot_ms", "all_snapshots_first_received_ms", "missing_snapshot_count",
    "registration_group_requested_count", "registration_group_accepted_count",
    "registration_requested_symbol_count", "registration_accepted_symbol_count",
    "registration_acceptance_granularity", "trade_event_received_symbol_count",
    "trade_event_symbol_count", "valid_trade_price_symbol_count",
    "valid_trade_price_symbol_coverage_pct", "no_trade_event_symbol_count",
    "trade_event_symbol_coverage_pct", "first_trade_event_ms", "trade_event_count",
    "trade_event_observation_started",
    "valid_trade_price_event_count", "invalid_trade_price_event_count",
    "missing_trade_event_symbol_count", "malformed_real_frame_count",
    "malformed_real_event_count", "first_valid_observation_ms",
    "all_symbols_first_observation_ms", "observation_window_elapsed_ms",
    "collection_elapsed_ms", "collection_status", "termination_reason",
    "final_error_status", "final_http_status", "final_http_endpoint", "retry_after_seconds",
    "request_attempt_count", "request_rtt_ms",
    "request_rtt_ms_avg", "request_rtt_ms_max", "request_rtt_sample_count",
    "api_call_count", "api_error_count", "failed_request_count", "empty_response_count",
    "malformed_response_count", "malformed_quote_row_count", "unexpected_symbol_count",
    "invalid_price_count", "rate_limit_count", "auth_failure_count",
    "connection_failure_count", "connection_drop_count", "registration_failure_count",
    "retry_count", "retry_wait_ms", "network_retry_count", "network_retry_wait_ms",
    "rate_limiter_wait_ms", "oauth_limiter_wait_ms",
    "oauth_request_attempt_count", "cooldown_wait_ms", "cooldown_wait_status",
    "cooldown_scheduled_ms", "registration_accepted", "login_success",
    "connection_attempt_count", "reconnect_count", "actual_api_client_ms",
    "http_elapsed_ms", "token_call_ms", "cache_mode",
    "cache_hit_count", "cache_miss_count", "cache_read_ms", "cache_age_ms",
    "cache_expired", "cache_expired_symbol_count", "cache_write_ms",
    "oauth_token_cache_source", "oauth_token_lookup_ms", "token_acquisition_ms",
    "registration_attempt_count", "registration_request_to_ack_ms",
    "last_registration_request_to_ack_ms", "time_to_registration_ms",
    "data_age_ms_avg", "data_age_ms_median", "data_age_ms_max", "timestamp_future_count",
    "source_timestamp_date_basis", "source_receive_delta_sample_count",
    "source_receive_delta_ms_avg", "source_receive_delta_ms_min",
    "source_receive_delta_ms_max",
)
DETAIL_FIELDS = (
    "round_id", "provider", "provider_metric_type", "session_type", "scope",
    "symbol_sha256", "symbol", "status", "observation_count", "trade_event_count",
    "trade_event_received", "valid_trade_price_event_count", "valid_trade_price_received",
    "registration_symbol_acceptance_status", "price_change_count",
    "observation_change_count", "first_received_at", "first_observation_ms",
    "first_after_registration_ms", "first_request_rtt_ms", "last_received_at",
    "original_received_at", "replay_at", "source_timestamp",
    "first_source_timestamp_raw", "last_source_timestamp_raw",
    "source_receive_delta_ms_first", "source_receive_delta_ms_last",
    "source_receive_delta_ms_min", "source_receive_delta_ms_max",
    "source_receive_delta_ms_avg", "source_receive_delta_sample_count", "last_price",
    "first_data_age_ms", "last_data_age_ms", "data_age_ms_avg", "data_age_ms_max",
    "timestamp_future_count", "cache_age_ms", "cache_expired", "no_data_reason",
)


async def run_suite(universe: Universe, providers: list[Any], *, scopes: tuple[int, ...],
                    session_type: str, duration_seconds: float,
                    poll_interval_seconds: float, rounds: int = 2,
                    session_now: datetime | None = None,
                    session_validation: dict[str, Any] | None = None) -> dict[str, Any]:
    session_context = session_validation or validate_session_label(session_type, now=session_now)
    if not scopes or any(scope not in SUPPORTED_SCOPES for scope in scopes):
        raise ValueError(f"scope는 {SUPPORTED_SCOPES} 중 하나 이상이어야 합니다.")
    for count in scopes:
        universe.select(count)
    if duration_seconds < 0 or poll_interval_seconds <= 0:
        raise ValueError("duration_seconds는 0 이상, poll_interval_seconds는 0보다 커야 합니다.")
    if rounds < 1 or rounds > 20:
        raise ValueError("rounds는 1~20 사이여야 합니다.")
    if not providers:
        raise ValueError("비교할 provider가 하나 이상 필요합니다.")
    if len({provider.name for provider in providers}) != len(providers):
        raise ValueError("provider 이름은 중복될 수 없습니다.")

    run_id = datetime.now(KST).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
    results: list[dict[str, Any]] = []
    execution_order: list[dict[str, str]] = []
    for round_index in range(rounds):
        round_id = f"R{round_index + 1:02d}"
        for scope_index, count in enumerate(scopes):
            symbols = universe.select(count)
            scope = f"T{count}"
            ordered_providers = (
                providers if (round_index + scope_index) % 2 == 0
                else list(reversed(providers))
            )
            for provider in ordered_providers:
                provider_started_at = datetime.now(KST).isoformat(timespec="milliseconds")
                result = await provider.collect(
                    symbols, scope=scope, session_type=session_type,
                    duration_seconds=duration_seconds,
                    poll_interval_seconds=poll_interval_seconds,
                )
                result["scope"] = scope
                result["round_id"] = round_id
                result["session_type"] = session_type
                result["market_state"] = session_context["market_state"]
                result["provider_started_at"] = result.get("started_at", provider_started_at)
                result["scope_symbols"] = list(symbols)
                result["symbol_sha256"] = symbol_hash(symbols)
                result["symbol_order_preserved"] = True
                result["run_id"] = run_id
                results.append(result)
                execution_order.append({
                    "round_id": round_id, "scope": scope,
                    "provider": provider.name,
                    "provider_started_at": result["provider_started_at"],
                })

    return {
        "schema_version": 2,
        "run_id": run_id,
        "tested_at": datetime.now(KST).isoformat(timespec="seconds"),
        "run_mode": "cache_replay" if all(
            item.get("run_mode") == "cache_replay" for item in results
        ) else "live",
        "session_type": session_type,
        "session_validation": session_context,
        "round_count": rounds,
        "duration_seconds": duration_seconds,
        "poll_interval_seconds": poll_interval_seconds,
        "universe_id": universe.universe_id,
        "universe_created_at": universe.created_at,
        "universe_source": universe.source,
        "universe_symbol_count": len(universe.symbols),
        "universe_symbols_sha256": universe.symbols_sha256,
        "universe_symbols": list(universe.symbols),
        "scope_order": list(scopes),
        "provider_execution_order": execution_order,
        "results": results,
        "interpretation": {
            "toss_rest": "snapshot_coverage_pct는 정상 가격 스냅샷이 있는 종목 비율입니다.",
            "kiwoom_ws_0b": "trade_event_symbol_coverage_pct는 관찰 구간에서 체결 이벤트가 온 종목 비율입니다. Toss 스냅샷 비율과 직접 비교하지 않습니다.",
            "data_age_ms": "소스 timestamp와 로컬 수신 시각의 차이입니다. REST RTT가 아닙니다.",
            "request_rtt_ms": "Toss HTTP 개별 시도의 계측 RTT입니다. Kiwoom WebSocket에는 해당하지 않습니다.",
            "cache_replay": "벤치마크 캐시 재생이며 라이브 수집 결과와 합산하지 않습니다.",
            "market_state": "실제 거래소 달력과 시장 상태는 확인하지 않아 unverified입니다.",
        },
    }


def _atomic_write_text(path: Path, text: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def write_results(payload: dict[str, Any], output_root: str | Path) -> dict[str, Path]:
    session = payload["session_type"]
    if session not in {"intraday", "after_hours"}:
        raise ValueError("결과는 intraday 또는 after_hours 세션으로 분리되어야 합니다.")
    run_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(payload["run_id"]))
    out_dir = Path(output_root) / session
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"benchmark_{run_id}.json"
    summary_path = out_dir / f"benchmark_{run_id}.csv"
    detail_path = out_dir / f"benchmark_symbols_{run_id}.csv"
    _atomic_write_text(json_path, json.dumps(payload, ensure_ascii=False, indent=2))

    summary_rows = []
    detail_rows = []
    for result in payload.get("results", []):
        summary_rows.append({field: result.get(field) for field in SUMMARY_FIELDS})
        for symbol_row in result.get("symbols", []):
            detail_rows.append({
                "round_id": result.get("round_id"),
                "provider": result.get("provider"),
                "provider_metric_type": result.get("provider_metric_type"),
                "session_type": result.get("session_type"),
                "scope": result.get("scope"),
                "symbol_sha256": result.get("symbol_sha256"),
                **{field: symbol_row.get(field) for field in DETAIL_FIELDS if field in symbol_row},
            })
    for path, fields, rows in (
        (summary_path, SUMMARY_FIELDS, summary_rows),
        (detail_path, DETAIL_FIELDS, detail_rows),
    ):
        temp = path.with_suffix(path.suffix + ".tmp")
        with temp.open("w", newline="", encoding="utf-8-sig") as fp:
            writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp, path)
    return {"json": json_path, "summary_csv": summary_path, "symbols_csv": detail_path}
