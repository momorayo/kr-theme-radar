from __future__ import annotations

"""P2 management actions that reuse the existing P1 collector and P2 caches."""
import csv
import hashlib
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
P1_SCRIPTS = ROOT / "project1" / "scripts"
P1_ACTIVE_MASTER = ROOT / "data" / "processed" / "toss" / "toss_theme_members_active.csv"
P2_SECTOR_CACHE = ROOT / "data" / "cache" / "toss_sector_stocks"
DAILY_RETURN_CACHE = ROOT / "data" / "cache" / "toss_daily_returns"
DAILY_CACHE_NAME = re.compile(r"^[A-Za-z0-9_-]+_\d{4}-\d{2}-\d{2}\.(?:json|tmp)$")

PREVIOUS_CLOSE_HISTORY = ROOT / "data" / "cache" / "previous_close_history.json"


def load_previous_close_history() -> dict[str, Any] | None:
    try:
        payload = json.loads(PREVIOUS_CLOSE_HISTORY.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_previous_close_history(payload: dict[str, Any]) -> dict[str, Any]:
    PREVIOUS_CLOSE_HISTORY.parent.mkdir(parents=True, exist_ok=True)
    tmp = PREVIOUS_CLOSE_HISTORY.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PREVIOUS_CLOSE_HISTORY)
    return payload



def _load_p1_collect() -> Callable:
    """Load the existing P1 collector by path without changing P1 modules."""
    import importlib.util

    if str(P1_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(P1_SCRIPTS))
    path = P1_SCRIPTS / "collector.py"
    spec = importlib.util.spec_from_file_location("p1_theme_master_collector", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("P1 테마 수집 모듈을 불러올 수 없습니다.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.collect


def _master_groups(master_path: Path) -> dict[str, dict[str, Any]]:
    if not master_path.is_file():
        raise FileNotFoundError(f"테마 마스터 파일이 없습니다: {master_path}")
    groups: dict[str, dict[str, Any]] = {}
    with master_path.open("r", newline="", encoding="utf-8-sig") as fp:
        for row in csv.DictReader(fp):
            sector_id = str(row.get("thema_grp_cd") or "").strip()
            theme_name = str(row.get("thema_nm") or "").strip()
            if not sector_id:
                continue
            theme = groups.setdefault(sector_id, {"name": theme_name, "members": [], "seen": set()})
            if theme_name:
                theme["name"] = theme_name
            symbol = str(row.get("stk_cd") or "").strip()
            symbol = symbol.zfill(6) if symbol.isdigit() and len(symbol) <= 6 else symbol.upper()
            if not re.fullmatch(r"[0-9A-Z]{6}", symbol):
                symbol = ""
            stock_name = str(row.get("stk_nm") or "").strip()
            if symbol and stock_name and symbol not in theme["seen"]:
                theme["seen"].add(symbol)
                theme["members"].append({"symbol": symbol, "name": stock_name})
    return groups


def load_master_universe(master_path: Path = P1_ACTIVE_MASTER) -> dict[str, str]:
    """Return unique Korean symbols from P1's current master CSV."""
    groups = _master_groups(Path(master_path))
    stocks: dict[str, str] = {}
    for theme in groups.values():
        for member in theme["members"]:
            stocks.setdefault(member["symbol"], member["name"])
    if not stocks:
        raise RuntimeError("테마 마스터에서 전일 종가 조회 대상 종목을 찾지 못했습니다.")
    return stocks


def sync_p2_sector_cache(
    master_path: Path = P1_ACTIVE_MASTER,
    cache_dir: Path = P2_SECTOR_CACHE,
    progress_callback=None,
) -> dict[str, int]:
    """Publish P1's successful master into P2's existing sector-member cache format."""
    groups = _master_groups(Path(master_path))
    target = Path(cache_dir)
    target.mkdir(parents=True, exist_ok=True)
    written = 0
    membership_count = 0
    for index, (sector_id, theme) in enumerate(groups.items(), 1):
        key = hashlib.sha256(f"KR:{sector_id}".encode("utf-8")).hexdigest()[:20]
        path = target / f"{key}.json"
        # P2's theme_scope_collector and analyzer consume ``code``. P1's
        # active master uses ``symbol`` semantics, so translate at this cache
        # boundary instead of copying P1's row shape into P2's cache.
        members = [
            {"code": member["symbol"], "name": member["name"]}
            for member in theme["members"]
        ]
        payload = {
            "sector_id": sector_id,
            "market_country": "KR",
            "cached_at": time.time(),
            "members": members,
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        written += 1
        membership_count += len(members)
        if progress_callback and (index % 25 == 0 or index == len(groups)):
            progress_callback({
                "stage": "p2_member_cache_sync", "done": index, "total": len(groups),
                "success": written, "failed": 0,
                "message": f"P2 테마 구성 캐시 반영 · {index}/{len(groups)} 테마",
            })
    return {"theme_count": written, "membership_count": membership_count}


def refresh_theme_master(
    progress_callback=None,
    *,
    collector_fn: Callable | None = None,
    master_path: Path = P1_ACTIVE_MASTER,
    cache_dir: Path = P2_SECTOR_CACHE,
) -> dict[str, Any]:
    """Run P1's all-theme collection, then synchronize its result into P2 cache."""
    collect = collector_fn or _load_p1_collect()
    result = collect(progress_callback)
    synced = sync_p2_sector_cache(
        master_path=master_path, cache_dir=cache_dir,
        progress_callback=progress_callback,
    )
    return {**result, "p2_sector_cache": synced}


def _daily_cache_files(cache_dir: Path) -> list[Path]:
    if not cache_dir.is_dir():
        return []
    return sorted(
        path for path in cache_dir.iterdir()
        if path.is_file() and DAILY_CACHE_NAME.fullmatch(path.name)
    )


def daily_cache_info(cache_dir: Path = DAILY_RETURN_CACHE) -> dict[str, Any]:
    files = _daily_cache_files(Path(cache_dir))
    return {
        "cache_file_count": sum(path.suffix == ".json" for path in files),
        "temporary_file_count": sum(path.suffix == ".tmp" for path in files),
        "target_file_count": len(files),
        "size_bytes": sum(path.stat().st_size for path in files),
        "cache_path": "data/cache/toss_daily_returns",
    }


def clear_daily_return_cache(
    cache_dir: Path = DAILY_RETURN_CACHE,
    *,
    confirmed_count: int | None = None,
) -> dict[str, Any]:
    """Delete only generated symbol/date close-cache files and verify the result."""
    target = Path(cache_dir)
    before = _daily_cache_files(target)
    if confirmed_count is not None and confirmed_count != len(before):
        raise ValueError("캐시 파일 수가 확인 화면과 달라졌습니다. 목록을 새로 고쳐 주세요.")
    removed = []
    errors = []
    for path in before:
        try:
            path.unlink()
            removed.append(path.name)
        except OSError as exc:
            errors.append({"file": path.name, "error": str(exc)[:180]})
    remaining = _daily_cache_files(target)
    return {
        "deleted_count": len(removed),
        "remaining_count": len(remaining),
        "verified_empty": not remaining,
        "errors": errors,
        "cache_path": "data/cache/toss_daily_returns",
    }


def _default_quote_fetcher(stocks, *, persist=False, progress_callback=None):
    if str(ROOT / "project2" / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "project2" / "scripts"))
    import quote_collector
    print(f"[P2-QUOTE-SOURCE] module={Path(quote_collector.__file__).resolve()}", flush=True)
    return quote_collector.collect_quotes(
        stocks, persist=persist, progress_callback=progress_callback
    )


def _default_toss_client_factory():
    if str(P1_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(P1_SCRIPTS))
    from toss_client import TossClient
    return TossClient()


def prefetch_previous_closes(
    progress_callback=None,
    *,
    master_path: Path = P1_ACTIVE_MASTER,
    quote_fetcher: Callable | None = None,
    client_factory: Callable | None = None,
    max_workers: int = 4,
) -> dict[str, Any]:
    """Fetch fresh price timestamps, then prefill missing per-symbol/date closes."""
    started = time.perf_counter()
    stocks = load_master_universe(Path(master_path))
    if quote_fetcher is None and client_factory is None:
        # LS t8407 supplies KRX current price and prior-session close (jnilclose)
        # in one request for up to 50 symbols. No local OCX process is required.
        if str(ROOT / "project2" / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "project2" / "scripts"))
        from ls_quote_client import LSQuoteClient
        from datetime import datetime, timezone, timedelta
        kst = timezone(timedelta(hours=9))
        quote_date = datetime.now(kst).date().isoformat()
        CACHE_DIR = DAILY_RETURN_CACHE
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if progress_callback:
            progress_callback({"stage": "previous_closes", "done": 0, "total": len(stocks),
                               "success": 0, "failed": 0,
                               "message": f"LS KRX 전일 종가 조회 · {len(stocks)}종목"})
        client = LSQuoteClient()
        ls_lookup_started = time.perf_counter()
        try:
            payload = client.prices(list(stocks))
            ls_quote_lookup_seconds = time.perf_counter() - ls_lookup_started
        finally:
            client.close()
        rows = payload.get("result", []) if isinstance(payload, dict) else []
        by_code = {str(row.get("stk_cd", "")).strip().upper(): row for row in rows}
        success = failed = 0
        errors = []
        for index, (symbol, name) in enumerate(stocks.items(), 1):
            row = by_code.get(symbol, {})
            price = row.get("previous_close")
            path = CACHE_DIR / f"{symbol}_{quote_date}.json"
            if isinstance(price, (int, float)) and price > 0:
                payload = {"status": "ok", "symbol": symbol, "previous_close": price,
                           "previous_session": None, "quote_date": quote_date,
                           "source": "ls_t8407_jnilclose", "market": "KRX",
                           "cached_at": datetime.now(kst).isoformat(timespec="seconds")}
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
                success += 1
            else:
                failed += 1
                errors.append({"stk_cd": symbol, "stk_nm": name, "error": "ls_previous_close_unavailable"})
            if progress_callback and (index % 25 == 0 or index == len(stocks)):
                progress_callback({"stage": "previous_closes", "done": index, "total": len(stocks),
                                   "success": success, "failed": failed,
                                   "cache_hits": 0, "new_requests": client.request_count,
                                   "message": f"LS KRX 전일 종가 조회 · {index}/{len(stocks)} · 성공 {success} · 실패 {failed}"})
        result = {"universe_symbol_count": len(stocks), "universe_source": "P1 active theme master",
                  "current_price_success_count": success, "current_price_failure_count": failed,
                  "quoted_symbol_count": success, "cache_hit_symbol_count": 0,
                  "cold_symbol_count": len(stocks), "candle_lookup_symbol_count": 0,
                  "ls_previous_close_lookup_symbol_count": success,
                  "ls_quote_lookup_seconds": round(ls_quote_lookup_seconds, 4),
                  "current_price_seconds": round(ls_quote_lookup_seconds, 4),
                  "previous_close_lookup_seconds": 0.0,
                  "return_calculation_seconds": 0.0,
                  "current_price_http_attempt_count": client.request_attempt_count,
                  "current_price_request_count": client.request_count,
                  "candle_http_attempt_count": 0,
                  "cache_hit_symbol_count": 0,
                  "cold_symbol_count": len(stocks),
                  "candle_lookup_symbol_count": 0,
                  "request_count": client.request_count,
                  "success_count": success, "failed_count": failed,
                  "total_seconds": round(time.perf_counter() - started, 4), "errors": errors,
                  "previous_close_source": "LS OpenAPI t8407 jnilclose (KRX)"}
        if progress_callback:
            progress_callback({"stage": "complete", "done": len(stocks), "total": len(stocks),
                               "success": success, "failed": failed,
                               "message": f"LS KRX 전일 종가 수집 완료 · 성공 {success} · 실패 {failed}"})
        return result

    fetch_quotes = quote_fetcher or _default_quote_fetcher
    default_provider_without_source_time = quote_fetcher is None
    if default_provider_without_source_time:
        if str(ROOT / "project2" / "scripts") not in sys.path:
            sys.path.insert(0, str(ROOT / "project2" / "scripts"))
        from quote_collector import SOURCE_TIMESTAMP_AVAILABLE
        default_provider_without_source_time = not SOURCE_TIMESTAMP_AVAILABLE

    def quote_progress(done, total, success, failed):
        if progress_callback:
            progress_callback({
                "stage": "current_prices",
                "done": done,
                "total": total,
                "success": success,
                "failed": failed,
                "message": f"현재가 기준시각 수집 · {done}/{total} · 성공 {success} · 실패 {failed}",
            })

    if progress_callback:
        progress_callback({
            "stage": "current_prices", "done": 0, "total": len(stocks),
            "success": 0, "failed": 0,
            "message": f"전일 종가 대상 종목 확인 · {len(stocks)}종목",
        })
    quote_started = time.perf_counter()
    if default_provider_without_source_time:
        # Do not spend hundreds of ka10001 calls to obtain prices whose market
        # date cannot be verified. Local received_at is not a market date.
        quote_result = {
            "quotes": {}, "errors": [], "request_count": 0,
            "request_attempt_count": 0, "retry_count": 0,
            "elapsed_seconds": 0.0,
            "diagnostics": {
                "skipped_no_source_timestamp_symbol_count": len(stocks),
                "reason": "provider_source_timestamp_unavailable",
            },
        }
        if progress_callback:
            progress_callback({
                "stage": "current_prices", "done": len(stocks), "total": len(stocks),
                "success": 0, "failed": len(stocks),
                "message": "원본 시세 시각 없음 · 시장 기준일을 확인할 수 없어 대상에서 제외",
            })
    else:
        quote_result = fetch_quotes(stocks, persist=False, progress_callback=quote_progress)
    current_price_seconds = float(quote_result.get("elapsed_seconds", time.perf_counter() - quote_started))

    if str(ROOT / "project2" / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "project2" / "scripts"))
    import member_return_collector as returns_collector

    quotes = {}
    quote_rows = quote_result.get("quotes", {})
    missing_symbols = sorted(set(stocks) - set(quote_rows))
    missing_price_symbols = []
    missing_timestamp_symbols = []
    if default_provider_without_source_time:
        missing_price_symbols.extend(missing_symbols)
        missing_timestamp_symbols.extend(missing_symbols)
    invalid_quote_details = []
    for symbol, quote in quote_rows.items():
        source_timestamp = (
            quote.get("source_timestamp")
            if "source_timestamp" in quote else quote.get("timestamp")
        )
        quote_date = returns_collector._as_date(source_timestamp)
        price_value = returns_collector._number(quote.get("cur_prc"))
        if price_value is None or quote_date is None:
            reasons = []
            if price_value is None:
                missing_price_symbols.append(symbol)
                reasons.append("missing_or_invalid_current_price")
            if quote_date is None:
                missing_timestamp_symbols.append(symbol)
                reasons.append("missing_or_invalid_timestamp")
            invalid_quote_details.append({
                "stk_cd": symbol,
                "stk_nm": stocks.get(symbol, quote.get("stk_nm", "")),
                "reasons": reasons,
                "cur_prc_present": quote.get("cur_prc") not in (None, ""),
                "timestamp_present": source_timestamp not in (None, ""),
            })
            continue
        quotes[symbol] = {
            "price": quote.get("cur_prc"),
            "timestamp": source_timestamp,
            # Force previous-close resolution even if /prices supplies a rate;
            # this operation's purpose is to persist the shared close cache.
            "change_pct": None,
        }

    price_missing = len(missing_symbols) + len(invalid_quote_details)
    symbols = list(quotes)
    worker_clients = []
    worker_clients_lock = threading.Lock()

    def make_client():
        client = (client_factory or _default_toss_client_factory)()
        with worker_clients_lock:
            worker_clients.append(client)
        return client

    totals = {
        "cache_hit_symbol_count": 0,
        "cold_symbol_count": 0,
        "candle_lookup_symbol_count": 0,
        "cache_read_seconds": 0.0,
        "previous_close_lookup_seconds": 0.0,
        "return_calculation_seconds": 0.0,
        "success_count": 0,
        "failure_count": 0,
    }
    lookup_started = time.perf_counter()
    if progress_callback:
        progress_callback({
            "stage": "previous_closes", "done": 0, "total": len(stocks),
            "success": 0, "failed": price_missing, "cache_hits": 0,
            "new_requests": 0,
            "message": "전일 종가 확인 시작 · 캐시 상태 집계 중",
        })

    all_returns = {}
    executor = ThreadPoolExecutor(max_workers=max(1, min(4, int(max_workers))), thread_name_prefix="p2-prefetch")
    try:
        for offset in range(0, len(symbols), 25):
            batch_symbols = symbols[offset:offset + 25]
            batch = {symbol: quotes[symbol] for symbol in batch_symbols}
            batch_metrics: dict[str, Any] = {}
            batch_returns = returns_collector.collect_member_returns(
                batch,
                executor=executor,
                client_factory=make_client,
                metrics=batch_metrics,
            )
            all_returns.update(batch_returns)
            for key in totals:
                totals[key] += batch_metrics.get(key, 0)
            done = min(offset + len(batch_symbols), len(symbols))
            if progress_callback:
                progress_callback({
                    "stage": "previous_closes", "done": done, "total": len(stocks),
                    "success": sum(item.get("change_pct") is not None for item in all_returns.values()),
                    "failed": price_missing + sum(item.get("change_pct") is None for item in all_returns.values()),
                    "cache_hits": totals["cache_hit_symbol_count"],
                    "new_requests": totals["candle_lookup_symbol_count"],
                    "message": f"전일 종가 조회 · {done}/{len(stocks)} · 성공 {totals['success_count']} · 실패 {price_missing + totals['failure_count']} · 캐시 {totals['cache_hit_symbol_count']} · 신규 대상 {totals['cold_symbol_count']} · API 조회 {totals['candle_lookup_symbol_count']}",
                })
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    previous_close_wall_seconds = time.perf_counter() - lookup_started

    for client in worker_clients:
        for metric in getattr(client, "request_metrics", []):
            totals.setdefault("candle_http_attempt_count", 0)
            totals["candle_http_attempt_count"] += int(metric.get("request_attempt_count", 0))
            totals.setdefault("candle_retry_count", 0)
            totals["candle_retry_count"] += int(metric.get("retry_count", 0))
            totals.setdefault("candle_rate_limiter_wait_seconds", 0.0)
            totals["candle_rate_limiter_wait_seconds"] += float(metric.get("rate_limiter_wait_seconds", 0.0))

    result = {
        "universe_symbol_count": len(stocks),
        "universe_source": "P1 active theme master",
        "master_last_modified": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(Path(master_path).stat().st_mtime)),
        "current_price_success_count": len(symbols),
        "current_price_failure_count": max(0, len(stocks) - len(symbols)),
        "current_price_matched_symbol_count": len(quote_rows),
        "current_price_unmatched_symbol_count": len(missing_symbols),
        "current_price_missing_price_count": len(missing_price_symbols),
        "current_price_missing_timestamp_count": len(missing_timestamp_symbols),
        "current_price_missing_both_count": len(set(missing_price_symbols) & set(missing_timestamp_symbols)),
        "current_price_invalid_quote_details": invalid_quote_details,
        "current_price_unmatched_symbols": missing_symbols,
        "current_price_collector_diagnostics": quote_result.get("diagnostics", {}),
        "current_price_collector_module": str(
            Path(sys.modules["quote_collector"].__file__).resolve()
        ) if "quote_collector" in sys.modules else None,
        "current_price_count_invariant": len(symbols) + price_missing == len(stocks),
        "current_price_request_count": quote_result.get("request_count", 0),
        "current_price_http_attempt_count": quote_result.get("request_attempt_count", 0),
        "current_price_retry_count": quote_result.get("retry_count", 0),
        "current_price_seconds": current_price_seconds,
        "quoted_symbol_count": len(symbols),
        "cache_hit_symbol_count": totals["cache_hit_symbol_count"],
        "cold_symbol_count": totals["cold_symbol_count"],
        "candle_lookup_symbol_count": totals["candle_lookup_symbol_count"],
        "candle_http_attempt_count": totals.get("candle_http_attempt_count", 0),
        "candle_retry_count": totals.get("candle_retry_count", 0),
        "candle_rate_limiter_wait_seconds": round(totals.get("candle_rate_limiter_wait_seconds", 0.0), 4),
        "previous_close_lookup_seconds": round(previous_close_wall_seconds, 4),
        "return_calculation_seconds": round(totals["return_calculation_seconds"], 4),
        "cache_read_seconds": round(totals["cache_read_seconds"], 4),
        "success_count": sum(item.get("change_pct") is not None for item in all_returns.values()),
        "failed_count": price_missing + sum(item.get("change_pct") is None for item in all_returns.values()),
        "candle_errors": [
            {"symbol": symbol, "status": item.get("status")}
            for symbol, item in all_returns.items()
            if item.get("change_pct") is None
        ],
        "total_seconds": round(time.perf_counter() - started, 4),
        "errors": (
            list(quote_result.get("errors", []))
            + [
                {
                    "stk_cd": item["stk_cd"],
                    "stk_nm": item["stk_nm"],
                    "error": ",".join(item["reasons"]),
                }
                for item in invalid_quote_details
            ]
        ),
    }
    if progress_callback:
        progress_callback({
            "stage": "complete", "done": len(stocks), "total": len(stocks),
            "success": result["success_count"], "failed": result["failed_count"],
            "cache_hits": result["cache_hit_symbol_count"],
            "new_requests": result["candle_lookup_symbol_count"],
            "result": result,
            "message": f"전일 종가 사전 수집 완료 · 성공 {result['success_count']}/{len(stocks)} · 실패 {result['failed_count']}",
        })
    return result
