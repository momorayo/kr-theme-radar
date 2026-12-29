from __future__ import annotations
import json, time, hashlib, re
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "project1" / "scripts"))
from toss_client import TossClient

RANK_TYPE = "TOP_GAINERS"
MARKET_COUNTRY = "KR"
RANK_DURATION = "1d"


def _find_list(payload: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        for value in payload.values():
            found = _find_list(value, keys)
            if found:
                return found
    return []


def _first(row: dict[str, Any], *keys: str):
    for key in keys:
        if row.get(key) is not None:
            return row[key]
    return None


def _number(value):
    try:
        if value is None or value == "":
            return None
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def collect_theme_scope(root: Path, scope: str, cache_ttl_seconds: int = 21600) -> dict[str, Any]:
    """Fetch Toss sector performance ranking, then constituents only for selected sectors.

    T10/T30/T50 select the first N rows from Toss's own sector ranking.
    ALL means all rows returned by the ranking API (maximum 100), not all 300
    sectors in the taxonomy.
    """
    limits = {"T10": 10, "T30": 30, "T50": 50, "ALL": None}
    if scope not in limits:
        raise ValueError("분석 범위는 T10/T30/T50/ALL 중 하나여야 합니다.")

    client = TossClient()
    started = time.perf_counter()
    request_metrics = getattr(client, "request_metrics", [])
    params = {"type": RANK_TYPE, "marketCountry": MARKET_COUNTRY, "duration": RANK_DURATION}
    payload = client.get("/api/v1/sectors/rankings", params)
    request_metrics = getattr(client, "request_metrics", [])
    ranking_request_metric = request_metrics[-1] if request_metrics else {}
    # Preserve the exact response for schema audits and future API changes.
    raw_dir = root / "data" / "raw" / "toss" / "p2_sector_rankings"
    raw_dir.mkdir(parents=True, exist_ok=True)
    from datetime import datetime
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    raw_path = raw_dir / f"sector_rankings_{run_id}.json"
    raw_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    rows = _find_list(payload, ("rankings", "sectors", "items"))
    if not rows:
        raise RuntimeError(
            "토스 섹터 랭킹 결과가 비어 있습니다. "
            f"요청조건 type={RANK_TYPE}, marketCountry={MARKET_COUNTRY}, duration={RANK_DURATION}. "
            f"원본 응답: {raw_path.relative_to(root)}"
        )

    limit = limits[scope]
    selected = rows if limit is None else rows[:limit]
    themes = []
    failures = []
    member_calls = 0
    cache_hits = 0
    cache_misses = 0
    cache_read_seconds = 0.0
    cache_write_seconds = 0.0
    member_fetch_wall_seconds = 0.0
    member_normalize_seconds = 0.0
    member_request_metric_start = len(getattr(client, "request_metrics", []))
    cache_dir = root / "data" / "cache" / "toss_sector_stocks"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for idx, row in enumerate(selected, 1):
        sector_id = str(_first(row, "id", "sectorId", "sector_id", "code") or "").strip()
        name = str(_first(row, "name", "sectorName", "sector_name") or "").strip()
        if not sector_id or not name:
            failures.append({"rank": idx, "row": row, "error": "섹터 ID 또는 이름 누락"})
            continue

        # API ranking changeRate is a ratio (e.g. 0.0179 = +1.79%).
        change_rate = _number(_first(row, "changeRate", "change_rate", "changePct"))
        trading_amount = _number(_first(row, "tradingAmount", "trading_amount"))
        rank = _first(row, "rank")
        try:
            cache_key = hashlib.sha256(f"{MARKET_COUNTRY}:{sector_id}".encode("utf-8")).hexdigest()[:20]
            cache_path = cache_dir / f"{cache_key}.json"
            cached = None
            cache_read_started = time.perf_counter()
            if cache_path.exists():
                try:
                    cache_obj = json.loads(cache_path.read_text(encoding="utf-8"))
                    age = time.time() - float(cache_obj.get("cached_at", 0))
                    if age <= max(0, cache_ttl_seconds):
                        cached = cache_obj.get("members")
                except (OSError, ValueError, TypeError, json.JSONDecodeError):
                    cached = None
            cache_read_seconds += time.perf_counter() - cache_read_started
            if isinstance(cached, list):
                clean = cached
                cache_hits += 1
            else:
                cache_misses += 1
                # Deliberately sequential: no fan-out or concurrent sector requests.
                member_started = time.perf_counter()
                member_payload = client.sector_stocks(sector_id, market_country=MARKET_COUNTRY)
                member_fetch_wall_seconds += time.perf_counter() - member_started
                normalize_started = time.perf_counter()
                members_raw = _find_list(member_payload, ("stocks", "items", "sectorStocks"))
                clean, seen = [], set()
                for member in members_raw:
                    code = str(_first(member, "symbol", "stockCode", "stock_code", "code") or "").strip()
                    code = code.upper()
                    if code.isdigit() and len(code) <= 6:
                        code = code.zfill(6)
                    elif not re.fullmatch(r"[0-9A-Z]{6}", code):
                        continue
                    stock_name = str(_first(member, "name", "stockName", "stock_name") or "").strip()
                    if not code or code in seen:
                        continue
                    seen.add(code)
                    clean.append({"code": code, "name": stock_name})
                member_normalize_seconds += time.perf_counter() - normalize_started
                member_calls += 1
                # Persist only successful responses; atomic replace avoids partial cache files.
                cache_write_started = time.perf_counter()
                tmp_path = cache_path.with_suffix(".tmp")
                tmp_path.write_text(json.dumps({
                    "sector_id": sector_id, "market_country": MARKET_COUNTRY,
                    "cached_at": time.time(), "members": clean,
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp_path.replace(cache_path)
                cache_write_seconds += time.perf_counter() - cache_write_started
            themes.append({
                "code": sector_id,
                "name": name,
                "members": clean,
                "source_rank": int(rank) if str(rank or "").isdigit() else idx,
                "sector_change_pct": change_rate * 100 if change_rate is not None else None,
                "trading_amount": trading_amount,
                "ranking_raw": row,
            })
        except Exception as exc:
            failures.append({"rank": idx, "sector_id": sector_id, "name": name, "error": str(exc)})

    if failures:
        raise RuntimeError(
            f"선택한 섹터 {len(selected)}개 중 {len(failures)}개 구성 종목 조회/정규화 실패: "
            + "; ".join(f"{x.get('name', x.get('rank'))}: {x['error']}" for x in failures[:5])
        )
    if not themes:
        raise RuntimeError("토스 섹터 랭킹에서 유효한 테마를 확보하지 못했습니다.")

    request_metrics = getattr(client, "request_metrics", [])
    member_requests = request_metrics[member_request_metric_start:]
    ranking_seconds = float(ranking_request_metric.get("total_seconds", 0.0))
    member_http_seconds = sum(
        float(attempt.get("http_seconds", 0.0))
        for request in member_requests
        for attempt in ([request.get("last_attempt", {})] if request.get("last_attempt") else [])
    )
    member_limiter_wait_seconds = sum(
        float(attempt.get("limiter_reported_wait_seconds", 0.0))
        for request in member_requests
        for attempt in ([request.get("last_attempt", {})] if request.get("last_attempt") else [])
    )
    telemetry = {
        "scope": scope,
        "ranking_request": ranking_request_metric,
        "ranking_request_seconds": ranking_seconds,
        "member_fetch_wall_seconds": member_fetch_wall_seconds,
        "member_http_elapsed_seconds": member_http_seconds,
        "member_rate_limiter_wait_seconds": member_limiter_wait_seconds,
        "member_normalize_seconds": member_normalize_seconds,
        "cache_read_seconds": cache_read_seconds,
        "cache_write_seconds": cache_write_seconds,
        "member_api_calls": member_calls,
        "member_cache_hits": cache_hits,
        "member_cache_misses": cache_misses,
        "member_requests": member_requests,
        "token_metrics": getattr(client, "token_metrics", []),
        "total_seconds": time.perf_counter() - started,
    }
    perf_dir = root / "data" / "processed" / "performance"
    perf_dir.mkdir(parents=True, exist_ok=True)
    perf_path = perf_dir / f"p2_theme_scope_{run_id}.json"
    perf_path.write_text(json.dumps(telemetry, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[P2-TIMING] toss_sector_rank={time.perf_counter()-started:.3f}s "
        f"ranked={len(rows)} selected={len(themes)} member_calls={member_calls} "
        f"cache_hits={cache_hits} cache_misses={cache_misses} scope={scope}",
        flush=True,
    )
    print(
        f"[P2-PERF2] scope={scope} ranking={ranking_seconds:.3f}s "
        f"member_wall={member_fetch_wall_seconds:.3f}s member_http={member_http_seconds:.3f}s "
        f"cache_read={cache_read_seconds:.3f}s cache_write={cache_write_seconds:.3f}s "
        f"detail={perf_path.relative_to(root)}",
        flush=True,
    )
    return {
        "themes": themes,
        "rank_collected_count": len(rows),
        "selected_theme_count": len(themes),
        "member_api_calls": member_calls,
        "member_cache_hits": cache_hits,
        "member_cache_misses": cache_misses,
        "member_cache_ttl_seconds": cache_ttl_seconds,
        "ranking_request_seconds": ranking_seconds,
        "member_fetch_wall_seconds": member_fetch_wall_seconds,
        "member_api_calls": member_calls,
        "member_cache_hits": cache_hits,
        "total_seconds": telemetry["total_seconds"],
        "scope": scope,
        "ranking_source": "Toss GET /api/v1/sectors/rankings",
        "ranking_type": RANK_TYPE,
        "market_country": MARKET_COUNTRY,
        "duration": RANK_DURATION,
        "ranking_raw_file": str(raw_path.relative_to(root)),
        "all_scope_note": "ALL은 섹터 랭킹 API가 반환한 전체 순위(최대 100개)를 의미하며, 300개 전체 분류 조회가 아닙니다.",
        "performance_file": str(perf_path.relative_to(root)),
    }


# Backward-compatible private alias used by existing adapter tests.
_list = _find_list
