from __future__ import annotations
import csv, json, time
from datetime import datetime
from pathlib import Path
from quote_collector import collect_quotes
from theme_scope_collector import collect_theme_scope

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

    # Only symbols belonging to the selected T10/T30/T50 sector set are queried.
    quote_result = collect_quotes(unique) if unique else {
        "quotes": {}, "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "success_count": 0, "failure_count": 0, "errors": [], "request_count": 0, "csv_file": None,
    }
    quotes = quote_result["quotes"]
    results = []
    for theme in themes:
        members = []
        for member in theme["members"]:
            quote = quotes.get(member["code"], {})
            members.append({
                "code": member["code"],
                "name": quote.get("stk_nm") or member["name"],
                "price": quote.get("cur_prc"),
                "timestamp": quote.get("timestamp"),
                "currency": quote.get("currency", "KRW"),
                "quote_status": quote.get("status", "missing"),
            })
        valid_prices = sum(1 for member in members if member["price"] not in (None, ""))
        results.append({
            "code": theme["code"], "name": theme["name"],
            "source_rank": theme["source_rank"],
            "mean_return": theme.get("sector_change_pct"),
            "median_return": None,
            "up_count": None, "down_count": None, "flat_count": None,
            "up_ratio": None,
            "trading_amount": theme.get("trading_amount"),
            "member_count": len(members), "valid_count": valid_prices,
            "invalid_count": len(members) - valid_prices,
            "best_stock": None, "worst_stock": None,
            "members": members,
        })

    # Toss's sector ranking order is authoritative. Do not re-rank by a home-made
    # average of member stocks: the official sector performance is the radar signal.
    results.sort(key=lambda x: x["source_rank"])
    for index, item in enumerate(results, 1):
        item["return_rank"] = index

    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = RESULT_DIR / f"theme_performance_{run_id}.csv"
    fields = ["return_rank", "source_rank", "code", "name", "sector_change_pct", "trading_amount", "member_count", "priced_count", "unpriced_count"]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for item in results:
            writer.writerow({
                "return_rank": item["return_rank"], "source_rank": item["source_rank"],
                "code": item["code"], "name": item["name"],
                "sector_change_pct": "" if item["mean_return"] is None else round(item["mean_return"], 6),
                "trading_amount": "" if item["trading_amount"] is None else item["trading_amount"],
                "member_count": item["member_count"], "priced_count": item["valid_count"],
                "unpriced_count": item["invalid_count"],
            })

    elapsed = time.perf_counter() - started
    print(
        f"[P2-TIMING] ANALYZER_TOTAL={elapsed:.3f}s scope={scope} "
        f"themes={len(results)} selected_unique_stocks={len(unique)}",
        flush=True,
    )
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scope": scope,
        "theme_rank_source": "Toss Sector Ranking TOP_GAINERS / 1d",
        "rank_collected_count": scope_result["rank_collected_count"],
        "source_file": "Toss /api/v1/sectors/rankings + /api/v1/sectors/{sectorId}/stocks",
        "source_type": "live_toss_sector_ranking",
        "quote_source": "Toss REST API /api/v1/prices",
        "quote_collected_at": quote_result["collected_at"],
        "quote_success_count": quote_result["success_count"],
        "quote_failure_count": quote_result["failure_count"],
        "quote_request_count": quote_result.get("request_count", 0),
        "theme_count": len(results), "selected_theme_count": len(results),
        "membership_count": membership_count, "unique_stock_count": len(unique),
        "duplicate_pairs_removed": membership_count - len(unique),
        "invalid_return_count": None,
        "ranking_method": "토스 공식 섹터 랭킹 TOP_GAINERS, KR, 1d의 응답 순위를 그대로 사용합니다. 종목 현재가는 선택된 테마 구성 종목에 대해서만 조회합니다.",
        "ranking_type": scope_result["ranking_type"],
        "ranking_duration": scope_result["duration"],
        "all_scope_note": scope_result["all_scope_note"],
        "themes": results,
        "csv_file": str(csv_path.relative_to(ROOT)) if csv_path.is_relative_to(ROOT) else str(csv_path),
        "quote_csv_file": quote_result.get("csv_file"),
        "ranking_raw_file": scope_result["ranking_raw_file"],
    }
