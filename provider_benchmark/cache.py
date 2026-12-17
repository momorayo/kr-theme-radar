from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .metrics import KST, parse_source_timestamp, as_kst_iso
from .universe import symbol_hash


class QuoteCache:
    """Isolated benchmark-only quote cache; never reads or clears P1/P2 caches."""

    def __init__(self, root: str | Path, *, ttl_seconds: float = 300.0):
        if ttl_seconds <= 0:
            raise ValueError("cache TTL은 0보다 커야 합니다.")
        self.root = Path(root)
        self.ttl_seconds = float(ttl_seconds)

    def _path(self, provider: str, session_type: str, scope: str, symbols: tuple[str, ...]) -> Path:
        digest = symbol_hash(symbols)
        return self.root / session_type / provider / f"{scope}_{digest[:16]}.json"

    def store(self, provider: str, session_type: str, scope: str, symbols: tuple[str, ...],
              result: dict[str, Any]) -> float:
        started = time.perf_counter()
        target = self._path(provider, session_type, scope, symbols)
        target.parent.mkdir(parents=True, exist_ok=True)
        quote_rows = {
            row["symbol"]: {
                "last_price": row.get("last_price"),
                "source_timestamp": row.get("source_timestamp"),
                "original_received_at": row.get("last_received_at"),
            }
            for row in result.get("symbols", [])
            if row.get("status") == "observed"
        }
        payload = {
            "schema_version": 2,
            "provider": provider,
            "session_type": session_type,
            "scope": scope,
            "symbols": list(symbols),
            "symbols_sha256": symbol_hash(symbols),
            "cached_at": datetime.now(KST).isoformat(timespec="milliseconds"),
            "quotes": quote_rows,
        }
        temp = target.with_suffix(target.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, target)
        return round((time.perf_counter() - started) * 1000, 3)

    def replay(self, provider: str, session_type: str, scope: str,
               symbols: tuple[str, ...], *, now: datetime | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        replay_at = now or datetime.now(KST)
        if replay_at.tzinfo is None:
            replay_at = replay_at.replace(tzinfo=KST)
        replay_at = replay_at.astimezone(KST)
        path = self._path(provider, session_type, scope, symbols)
        payload: dict[str, Any] | None = None
        invalid_cache = False
        if path.is_file():
            try:
                candidate = json.loads(path.read_text(encoding="utf-8"))
                if (isinstance(candidate, dict)
                        and candidate.get("schema_version") in (1, 2)
                        and candidate.get("symbols_sha256") == symbol_hash(symbols)
                        and candidate.get("symbols") == list(symbols)
                        and candidate.get("session_type") == session_type
                        and candidate.get("provider") == provider
                        and isinstance(candidate.get("quotes"), dict)):
                    payload = candidate
                else:
                    invalid_cache = True
            except (OSError, ValueError, TypeError):
                invalid_cache = True
        read_ms = round((time.perf_counter() - started) * 1000, 3)

        cached_at = None
        cache_age_ms = None
        cache_expired: bool | None = None
        if payload is not None:
            cached_at = parse_source_timestamp(payload.get("cached_at"), replay_at)
            if cached_at is None:
                cache_expired = True
                invalid_cache = True
            else:
                cache_age_ms = round((replay_at - cached_at).total_seconds() * 1000, 3)
                cache_expired = cache_age_ms < 0 or cache_age_ms > self.ttl_seconds * 1000

        quotes = payload.get("quotes", {}) if payload else {}
        quote_rows: list[dict[str, Any]] = []
        hit_count = 0
        expired_count = 0
        for symbol in symbols:
            quote = quotes.get(symbol)
            valid_quote = isinstance(quote, dict) and quote.get("last_price") not in (None, "")
            original_received = None
            source_timestamp = None
            price = None
            original_data_age_ms = None
            if valid_quote:
                original_received = quote.get("original_received_at") or quote.get("last_received_at")
                source_timestamp = quote.get("source_timestamp") or quote.get("last_source_timestamp")
                price = quote.get("last_price")
                received_dt = parse_source_timestamp(original_received, replay_at)
                source_dt = parse_source_timestamp(source_timestamp, replay_at)
                if received_dt is not None and source_dt is not None:
                    age = (received_dt - source_dt).total_seconds() * 1000
                    original_data_age_ms = round(age, 3) if age >= 0 else None

            if valid_quote and cache_expired is True:
                status = "cache_expired"
                expired_count += 1
            elif valid_quote and cache_expired is False:
                status = "cache_hit"
                hit_count += 1
            else:
                status = "cache_miss"

            quote_rows.append({
                "symbol": symbol,
                "status": status,
                "observation_count": None,
                "price_change_count": None,
                "observation_change_count": None,
                "first_received_at": None,
                "first_observation_ms": None,
                "first_after_registration_ms": None,
                "first_request_rtt_ms": None,
                "last_received_at": None,
                "original_received_at": original_received,
                "replay_at": as_kst_iso(replay_at),
                "source_timestamp": source_timestamp,
                "last_price": price,
                "first_data_age_ms": original_data_age_ms,
                "last_data_age_ms": original_data_age_ms,
                "data_age_ms_avg": original_data_age_ms,
                "data_age_ms_max": original_data_age_ms,
                "timestamp_future_count": int(original_received is not None
                                               and source_timestamp is not None
                                               and original_data_age_ms is None),
                "cache_age_ms": cache_age_ms,
                "cache_expired": cache_expired,
                "no_data_reason": "cache_expired" if status == "cache_expired"
                else "benchmark_cache_miss" if status == "cache_miss" else None,
            })

        return {
            "provider": provider,
            "provider_metric_type": "cache_replay",
            "scope": scope,
            "session_type": session_type,
            "run_mode": "cache_replay",
            "cache_mode": "replay_only",
            "started_at": as_kst_iso(replay_at),
            "replay_at": as_kst_iso(replay_at),
            "cached_at": as_kst_iso(cached_at) if cached_at else None,
            "cache_age_ms": cache_age_ms,
            "cache_expired": cache_expired,
            "cache_expired_symbol_count": expired_count,
            "requested_symbol_count": len(symbols),
            "observed_symbol_count": None,
            "missing_observation_symbol_count": None,
            "observation_count": None,
            "first_valid_observation_ms": None,
            "all_symbols_first_observation_ms": None,
            "collection_elapsed_ms": None,
            "cache_read_ms": read_ms,
            "cache_hit_ms": read_ms if hit_count else None,
            "cache_hit_mean_ms": None,
            "cache_hit_count": hit_count,
            "cache_miss_count": sum(row["status"] == "cache_miss" for row in quote_rows),
            "snapshot_count": None,
            "snapshot_coverage_pct": None,
            "trade_event_symbol_count": None,
            "trade_event_count": None,
            "request_rtt_ms": None,
            "request_rtt_ms_avg": None,
            "request_rtt_ms_max": None,
            "request_rtt_sample_count": 0,
            "api_call_count": 0,
            "api_error_count": 0,
            "failed_request_count": 0,
            "rate_limit_count": 0,
            "actual_api_client_ms": None,
            "http_elapsed_ms": None,
            "rate_limiter_wait_ms": None,
            "errors": ([{"category": "invalid_or_expired_cache", "phase": "cache"}]
                       if invalid_cache or cache_expired else []),
            "symbols": quote_rows,
        }


class CacheReplayProvider:
    def __init__(self, cache: QuoteCache, provider: str):
        self.cache = cache
        self.name = provider

    async def collect(self, symbols: tuple[str, ...], *, scope: str, session_type: str,
                      duration_seconds: float, poll_interval_seconds: float) -> dict[str, Any]:
        return await asyncio.to_thread(self.cache.replay, self.name, session_type, scope, symbols)


class CacheWritingProvider:
    def __init__(self, wrapped: Any, cache: QuoteCache):
        self.wrapped = wrapped
        self.cache = cache
        self.name = wrapped.name

    async def collect(self, symbols: tuple[str, ...], *, scope: str, session_type: str,
                      duration_seconds: float, poll_interval_seconds: float) -> dict[str, Any]:
        result = await self.wrapped.collect(
            symbols, scope=scope, session_type=session_type,
            duration_seconds=duration_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
        result["run_mode"] = "live"
        result["cache_write_ms"] = self.cache.store(
            self.name, session_type, scope, symbols, result,
        )
        return result
