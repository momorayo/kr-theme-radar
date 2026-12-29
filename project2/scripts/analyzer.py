from __future__ import annotations
import csv, time
from datetime import datetime
from pathlib import Path
from statistics import mean, median
from quote_collector import collect_quotes
from theme_scope_collector import collect_theme_scope
from quote_freshness import summarize_quote_freshness

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "processed"
RESULT_DIR = OUT / "theme_performance"


def _number(value):
    try:
        if value is None or value == "":
            return None
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _theme_member_stats(members: list[dict]) -> dict:
    known = [m for m in members if m.get("change_pct") is not None]
    changes = [float(m["change_pct"]) for m in known]
    up = [m for m in known if m["change_pct"] > 0]
    down = [m for m in known if m["change_pct"] < 0]
    flat = [m for m in known if m["change_pct"] == 0]
    best = max(known, key=lambda m: m["change_pct"]) if known else None
    worst = min(known, key=lambda m: m["change_pct"]) if known else None
    return {
        "member_mean_return": mean(changes) if changes else None,
        "median_return": median(changes) if changes else None,
        "up_count": len(up), "down_count": len(down), "flat_count": len(flat),
        "up_ratio": (len(up) / len(known) * 100.0) if known else None,
        "return_coverage_count": len(known),
        "best_stock": ({"code": best["code"], "name": best["name"], "change_pct": best["change_pct"]} if best else None),
        "worst_stock": ({"code": worst["code"], "name": worst["name"], "change_pct": worst["change_pct"]} if worst else None),
    }


def analyze(scope="T10"):
    started = time.perf_counter()
    scope_result = collect_theme_scope(ROOT, scope)
    themes = []
    unique: dict[str, str] = {}
    membership_count = 0
    for theme in scope_result["themes"]:
        clean_members = []
        seen_in_theme = set()
        for member in theme["members"]:
            code = member["code"]
            if code in seen_in_theme:
                continue
            seen_in_theme.add(code)
            clean_members.append({"code": code, "name": member["name"]})
            unique.setdefault(code, member["name"])
        membership_count += len(clean_members)
        themes.append({**theme, "members": clean_members})

    quote_result = collect_quotes(unique) if unique else {
        "quotes": {}, "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "success_count": 0, "failure_count": 0, "errors": [], "request_count": 0, "csv_file": None,
    }
    quotes = quote_result["quotes"]
    results = []
    summary_started = time.perf_counter()
    for theme in themes:
        members = []
        for member in theme["members"]:
            quote = quotes.get(member["code"], {})
            members.append({
                "code": member["code"],
                "name": quote.get("stk_nm") or member["name"],
                "price": quote.get("cur_prc"),
                "change_pct": _number(quote.get("change_pct")),
                "timestamp": quote.get("timestamp"),
                "source_timestamp": quote.get("source_timestamp", quote.get("timestamp")),
                "received_at": quote.get("received_at"),
                "change_pct_source": quote.get("change_pct_source"),
                "previous_close": quote.get("previous_close"),
                "quote_provider": quote.get("quote_provider"),
                "timestamp_status": quote.get("timestamp_status", "missing"),
                "timestamp_age_seconds": quote.get("timestamp_age_seconds"),
                "currency": quote.get("currency", "KRW"),
                "quote_status": quote.get("status", "missing"),
            })
        valid_prices = sum(1 for member in members if member["price"] not in (None, ""))
        stats = _theme_member_stats(members)
        results.append({
            "code": theme["code"], "name": theme["name"],
            "source_rank": theme["source_rank"],
            # mean_return remains the official Toss sector return for backward compatibility.
            "mean_return": theme.get("sector_change_pct"),
            "sector_change_pct": theme.get("sector_change_pct"),
            **stats,
            "trading_amount": theme.get("trading_amount"),
            "member_count": len(members), "valid_count": valid_prices,
            "invalid_count": len(members) - valid_prices,
            "members": members,
        })

    # Toss's official sector ranking remains the primary radar order.
    results.sort(key=lambda x: x["source_rank"])
    for index, item in enumerate(results, 1):
        item["return_rank"] = index
    initial_summary_seconds = time.perf_counter() - summary_started

    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = RESULT_DIR / f"theme_performance_{run_id}.csv"
    fields = ["return_rank", "source_rank", "code", "name", "sector_change_pct", "member_mean_return", "median_return", "up_count", "down_count", "flat_count", "up_ratio", "return_coverage_count", "trading_amount", "member_count", "priced_count", "unpriced_count"]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for item in results:
            writer.writerow({
                "return_rank": item["return_rank"], "source_rank": item["source_rank"],
                "code": item["code"], "name": item["name"],
                "sector_change_pct": "" if item["sector_change_pct"] is None else round(item["sector_change_pct"], 6),
                "member_mean_return": "" if item["member_mean_return"] is None else round(item["member_mean_return"], 6),
                "median_return": "" if item["median_return"] is None else round(item["median_return"], 6),
                "up_count": item["up_count"], "down_count": item["down_count"], "flat_count": item["flat_count"],
                "up_ratio": "" if item["up_ratio"] is None else round(item["up_ratio"], 6),
                "return_coverage_count": item["return_coverage_count"],
                "trading_amount": "" if item["trading_amount"] is None else item["trading_amount"],
                "member_count": item["member_count"], "priced_count": item["valid_count"],
                "unpriced_count": item["invalid_count"],
            })

    elapsed = time.perf_counter() - started
    print(f"[P2-TIMING] ANALYZER_TOTAL={elapsed:.3f}s scope={scope} themes={len(results)} selected_unique_stocks={len(unique)}", flush=True)
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "timings": {
            "theme_scope_seconds": scope_result.get("total_seconds"),
            "current_price_seconds": quote_result.get("elapsed_seconds"),
            "initial_theme_summary_seconds": initial_summary_seconds,
            "analysis_total_seconds": elapsed,
        },
        "scope": scope, "theme_rank_source": "Toss Sector Ranking TOP_GAINERS / 1d",
        "rank_collected_count": scope_result["rank_collected_count"],
        "source_file": "Toss /api/v1/sectors/rankings + /api/v1/sectors/{sectorId}/stocks",
        "source_type": "live_toss_sector_ranking", "quote_source": "LS증권 OpenAPI t8407 (KRX)",
        "quote_collected_at": quote_result["collected_at"],
        "quote_freshness": quote_result.get("quote_freshness", summarize_quote_freshness(quotes)),
        "quote_success_count": quote_result["success_count"], "quote_failure_count": quote_result["failure_count"],
        "quote_request_count": quote_result.get("request_count", 0),
        "theme_count": len(results), "selected_theme_count": len(results),
        "membership_count": membership_count, "unique_stock_count": len(unique),
        "duplicate_pairs_removed": membership_count - len(unique),
        "return_coverage_count": sum(t["return_coverage_count"] for t in results),
        "ranking_method": "토스 공식 섹터 랭킹 TOP_GAINERS, KR, 1d의 응답 순위를 유지합니다. 구성 종목 수익률 통계는 개별 가격 응답에 등락률 또는 전일 종가가 제공될 때만 계산합니다.",
        "ranking_type": scope_result["ranking_type"], "ranking_duration": scope_result["duration"],
        "all_scope_note": scope_result["all_scope_note"], "themes": results,
        "csv_file": str(csv_path.relative_to(ROOT)) if csv_path.is_relative_to(ROOT) else str(csv_path),
        "quote_csv_file": quote_result.get("csv_file"), "ranking_raw_file": scope_result["ranking_raw_file"],
    }
