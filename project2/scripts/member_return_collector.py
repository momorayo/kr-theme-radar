from __future__ import annotations

"""Lazy constituent daily-return lookup using Toss daily candles.

The normal P2 ranking/current-price analysis does not call this module.
Daily results are cached per symbol and quote trading date so opening a theme
detail view does not repeatedly call the candles endpoint.
"""
import json
import math
import re
import sys
import threading
import time
from concurrent.futures import Executor
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
from toss_client import TossClient

# Korea uses UTC+09:00 year-round. Use a fixed offset so this module does not
# depend on the OS IANA timezone database (tzdata / Asia/Seoul).
KST = timezone(timedelta(hours=9), name="KST")
CACHE_DIR = ROOT / "data" / "cache" / "toss_daily_returns"
MAX_CANDLE_WORKERS = 4
_WORKER_STATE = threading.local()
_CACHE_LOCKS: dict[str, threading.Lock] = {}
_CACHE_LOCKS_GUARD = threading.Lock()


def _records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("candles", "result", "items", "data", "prices"):
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        for value in payload.values():
            found = _records(value)
            if found:
                return found
    return []


def _as_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        number = int(value)
        # API timestamps may be Unix seconds or milliseconds.
        if number > 10_000_000_000:
            number /= 1000
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc).astimezone(KST).date()
        except (OverflowError, OSError, ValueError):
            return None
    raw = str(value).strip()
    # Date-only values are already session labels; ISO timestamps are converted to KST.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST).date()
    except ValueError:
        return None


def _number(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        result = float(str(value).replace(",", ""))
        return result if result > 0 else None
    except (TypeError, ValueError):
        return None


def _percentage(value: Any) -> float | None:
    """Parse an actual signed daily percentage without treating missing as zero."""
    try:
        if value is None or value == "":
            return None
        result = float(str(value).replace(",", ""))
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _cache_path(symbol: str, quote_date: date) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", symbol)
    return CACHE_DIR / f"{safe}_{quote_date.isoformat()}.json"


def _cache_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _CACHE_LOCKS_GUARD:
        return _CACHE_LOCKS.setdefault(key, threading.Lock())


def _read_cache(
    path: Path,
    *,
    symbol: str | None = None,
    quote_date: date | None = None,
) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("status") != "ok":
            return None
        if _number(data.get("previous_close")) is None:
            return None
        # The cache filename is keyed by symbol and trading date. Validate
        # stored metadata too whenever it is present; older files without a
        # symbol field remain compatible because the filename is authoritative.
        if symbol is not None and data.get("symbol") not in (None, symbol):
            return None
        if quote_date is not None:
            if data.get("quote_date") != quote_date.isoformat():
                return None
            if data.get("source") != "ls_t8407_jnilclose":
                previous_session = _as_date(data.get("previous_session"))
                if previous_session is None or previous_session >= quote_date:
                    return None
        return data
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return None


def _previous_close(rows: list[dict[str, Any]], quote_date: date) -> tuple[float | None, str | None]:
    candidates = []
    for row in rows:
        candle_date = _as_date(row.get("timestamp") or row.get("date") or row.get("time"))
        close = _number(row.get("closePrice") or row.get("close") or row.get("close_price"))
        if candle_date is not None and candle_date < quote_date and close is not None:
            candidates.append((candle_date, close))
    if not candidates:
        return None, None
    candle_date, close = max(candidates, key=lambda item: item[0])
    return close, candle_date.isoformat()


def _fetch_previous_close(
    symbol: str,
    quote: dict[str, Any],
    quote_date: date,
    *,
    client=None,
    client_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    path = _cache_path(symbol, quote_date)
    cache_source = "cache"
    # A second in-process collection may have populated this cache after the
    # initial cache scan. The per-key lock prevents duplicate candle requests.
    with _cache_lock(path):
        cached = _read_cache(path, symbol=symbol, quote_date=quote_date)
        if cached is None:
            cache_source = "api"
            try:
                if client_factory is not None:
                    factory_id = id(client_factory)
                    if getattr(_WORKER_STATE, "factory_id", None) != factory_id:
                        _WORKER_STATE.client = client_factory()
                        _WORKER_STATE.factory_id = factory_id
                    request_client = _WORKER_STATE.client
                else:
                    request_client = client
                payload = request_client.get(
                    "/api/v1/candles",
                    {"symbol": symbol, "interval": "1d", "count": 10, "adjusted": "false"},
                )
                rows = _records(payload)
                previous_close, previous_session = _previous_close(rows, quote_date)
                if previous_close is None:
                    return {
                        "status": "previous_close_unavailable",
                        "previous_close": None,
                        "previous_session": None,
                        "cache_source": cache_source,
                        "lookup_seconds": time.perf_counter() - started,
                    }
                cached = {
                    "status": "ok",
                    "symbol": symbol,
                    "previous_close": previous_close,
                    "previous_session": previous_session,
                    "quote_date": quote_date.isoformat(),
                    "cached_at": datetime.now(KST).isoformat(timespec="seconds"),
                }
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")
                temp.replace(path)
            except Exception as exc:
                return {
                    "status": f"candle_error: {str(exc)[:180]}",
                    "previous_close": None,
                    "previous_session": None,
                    "cache_source": cache_source,
                    "lookup_seconds": time.perf_counter() - started,
                }

    return {
        "status": "ok",
        "previous_close": _number(cached.get("previous_close")),
        "previous_session": cached.get("previous_session"),
        "cache_source": cache_source,
        "lookup_seconds": time.perf_counter() - started,
    }


def collect_member_returns(
    quotes: dict[str, dict[str, Any]],
    client=None,
    *,
    executor: Executor | None = None,
    client_factory: Callable[[], Any] | None = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return daily percentage changes for one selected theme's members.

    quote timestamp determines the trading date. If it is missing/invalid,
    the return is marked unavailable rather than guessing today's session.

    Existing callers that pass a client retain sequential behavior. P2's
    background path may pass a bounded executor and factory; every worker then
    owns its own HTTP session while TossClient instances continue to share the
    same SQLite-backed rate limiter and token store.
    """
    started = time.perf_counter()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    output: dict[str, dict[str, Any]] = {}
    pending: list[tuple[str, dict[str, Any], date]] = []
    close_by_symbol: dict[str, dict[str, Any]] = {}
    cache_read_seconds = 0.0
    cache_hit_count = 0
    direct_rate_count = 0
    ls_direct_rate_count = 0
    ls_previous_close_count = 0
    valid_quote_count = 0

    for symbol, quote in quotes.items():
        current = _number(quote.get("price"))
        if current is None:
            output[symbol] = {
                "change_pct": None,
                "status": "missing_current_price",
                "previous_close": None,
                "previous_session": None,
            }
            continue

        # Provider-supplied daily percentage can be used without inferring a
        # market date from the local receive timestamp.
        quote_change_pct = _percentage(quote.get("change_pct"))
        if (
            quote.get("change_pct_source") in ("ls_t8407_diff", "provider_response")
            and quote_change_pct is not None
        ):
            valid_quote_count += 1
            direct_rate_count += 1
            if quote.get("quote_provider") == "LS Securities":
                ls_direct_rate_count += 1
            if _number(quote.get("previous_close")) is not None:
                ls_previous_close_count += 1
            output[symbol] = {
                "change_pct": round(quote_change_pct, 4),
                "status": "ok",
                "previous_close": _number(quote.get("previous_close")),
                "previous_session": None,
                "return_source": quote.get("change_pct_source"),
            }
            continue

        # LS t8407 supplies the KRX prior-session close with the live quote.
        # Use that value directly; do not fall back to Toss candle history.
        ls_previous_close = _number(quote.get("previous_close"))
        if ls_previous_close is not None:
            change_pct = (current - ls_previous_close) / ls_previous_close * 100.0
            valid_quote_count += 1
            direct_rate_count += 1
            output[symbol] = {
                "change_pct": round(change_pct, 4),
                "status": "ok",
                "previous_close": ls_previous_close,
                "previous_session": None,
                "return_source": "ls_t8407_jnilclose",
            }
            continue

        if quote.get("quote_provider") == "LS Securities":
            output[symbol] = {
                "change_pct": None,
                "status": "ls_previous_close_unavailable",
                "previous_close": None,
                "previous_session": None,
            }
            continue

        source_timestamp = (
            quote.get("source_timestamp")
            if "source_timestamp" in quote else quote.get("timestamp")
        )
        quote_date = _as_date(source_timestamp)
        if quote_date is None:
            output[symbol] = {
                "change_pct": None,
                "status": "missing_timestamp",
                "previous_close": None,
                "previous_session": None,
            }
            continue
        valid_quote_count += 1

        # quote_collector only sets this when Toss supplied a documented rate or
        # previous close. Reuse it instead of requesting the daily candle again.
        quote_change_pct = _percentage(quote.get("change_pct"))
        if quote_change_pct is not None:
            direct_rate_count += 1
            output[symbol] = {
                "change_pct": round(quote_change_pct, 4),
                "status": "ok",
                "previous_close": _number(quote.get("previous_close")),
                "previous_session": quote.get("previous_session"),
            }
            continue

        path = _cache_path(symbol, quote_date)
        cache_started = time.perf_counter()
        cached = _read_cache(path, symbol=symbol, quote_date=quote_date)
        cache_read_seconds += time.perf_counter() - cache_started
        if cached is not None:
            cache_hit_count += 1
            close_by_symbol[symbol] = {
                "status": "ok",
                "previous_close": _number(cached.get("previous_close")),
                "previous_session": cached.get("previous_session"),
                "cache_source": "cache",
            }
            continue
        pending.append((symbol, quote, quote_date))

    lookup_started = time.perf_counter()
    if pending:
        if executor is None:
            # Preserve the previous public API behavior for synchronous callers.
            client = client or TossClient()
            for symbol, quote, quote_date in pending:
                close_by_symbol[symbol] = _fetch_previous_close(
                    symbol, quote, quote_date, client=client
                )
        else:
            factory = client_factory
            if factory is None:
                # Useful for injected/mock clients. Production P2 passes
                # TossClient as a factory so each worker has an independent
                # requests.Session and the same shared limiter database.
                factory = lambda: client or TossClient()
            futures = {
                symbol: executor.submit(
                    _fetch_previous_close,
                    symbol,
                    quote,
                    quote_date,
                    client_factory=factory,
                )
                for symbol, quote, quote_date in pending
            }
            for symbol, _, _ in pending:
                close_by_symbol[symbol] = futures[symbol].result()
    lookup_wall_seconds = time.perf_counter() - lookup_started

    calculation_started = time.perf_counter()
    request_count = 0
    pending_symbols = {symbol for symbol, _, _ in pending}
    for symbol, close_result in close_by_symbol.items():
        quote = quotes[symbol]
        if symbol in pending_symbols and close_result.get("cache_source") == "api":
            request_count += 1
        elif symbol in pending_symbols and close_result.get("cache_source") == "cache":
            cache_hit_count += 1
        if close_result.get("status") != "ok":
            output[symbol] = {
                "change_pct": None,
                "status": close_result.get("status", "previous_close_unavailable"),
                "previous_close": None,
                "previous_session": close_result.get("previous_session"),
            }
            continue
        current = _number(quote.get("price"))
        previous_close = _number(close_result.get("previous_close"))
        change_pct = ((current - previous_close) / previous_close * 100) if current is not None and previous_close else None
        output[symbol] = {
            "change_pct": round(change_pct, 4) if change_pct is not None else None,
            "status": "ok" if change_pct is not None else "previous_close_unavailable",
            "previous_close": previous_close,
            "previous_session": close_result.get("previous_session"),
        }
    calculation_seconds = time.perf_counter() - calculation_started

    output = {symbol: output[symbol] for symbol in quotes}
    if metrics is not None:
        metrics.update({
            "requested_symbol_count": len(quotes),
            "valid_quote_count": valid_quote_count,
            "direct_rate_symbol_count": direct_rate_count,
            "ls_direct_rate_symbol_count": ls_direct_rate_count,
            "ls_previous_close_symbol_count": ls_previous_close_count,
            "cache_hit_symbol_count": cache_hit_count,
            "cold_symbol_count": len(pending),
            "candle_lookup_symbol_count": request_count,
            "cache_read_seconds": cache_read_seconds,
            "previous_close_lookup_seconds": lookup_wall_seconds,
            "return_calculation_seconds": calculation_seconds,
            "total_seconds": time.perf_counter() - started,
            "success_count": sum(1 for item in output.values() if item.get("change_pct") is not None),
            "failure_count": sum(1 for item in output.values() if item.get("change_pct") is None),
        })
    print(
        f"[P2-TIMING] member_daily_returns={time.perf_counter()-started:.3f}s "
        f"stocks={len(quotes)} success={sum(1 for x in output.values() if x['change_pct'] is not None)}",
        flush=True,
    )
    return output
