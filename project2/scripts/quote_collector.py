from __future__ import annotations
import csv, json, time
from datetime import datetime
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
from toss_client import TossClient
from quote_freshness import quote_timestamp_diagnostic, summarize_quote_freshness


def _records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        value = payload.get("result")
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
        for key in ("prices", "items", "data", "quotes"):
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
        for value in payload.values():
            found = _records(value)
            if found:
                return found
    return []


def _change_percent(row: dict[str, Any], last_price: Any) -> float | None:
    """Return a stock's daily percentage only when the quote payload supports it.

    Toss's observed /api/v1/prices payload currently contains lastPrice/timestamp/currency
    only. We therefore never infer a percentage from lastPrice alone. If Toss adds a
    documented percentage or previous-close field, consume it conservatively.
    """
    percent_fields = ("changePct", "changePercent", "changePercentage", "fluctuationRate", "priceChangeRatePct")
    ratio_fields = ("changeRate", "change_rate", "flu_rt")
    for key in percent_fields:
        value = _number(row.get(key))
        if value is not None:
            return value
    for key in ratio_fields:
        value = _number(row.get(key))
        if value is not None:
            return value * 100.0

    previous_close = None
    for key in ("previousClose", "prevClose", "previous_close", "basePrice", "priorClose"):
        previous_close = _number(row.get(key))
        if previous_close is not None and previous_close != 0:
            break
    current = _number(last_price)
    if current is not None and previous_close not in (None, 0):
        return (current / previous_close - 1.0) * 100.0
    return None


def _number(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def collect_quotes(
    stocks: dict[str, str],
    *,
    persist: bool = True,
    progress_callback=None,
) -> dict[str, Any]:
    """Fetch current prices only for constituents of the selected top themes."""
    started = time.perf_counter()
    client = TossClient()
    codes = list(stocks)
    quotes: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []
    request_count = 0
    batch_diagnostics: list[dict[str, Any]] = []
    unmatched_code_count = 0
    unmatched_code_samples: list[str] = []
    raw_response_row_count = 0
    for offset in range(0, len(codes), 200):
        batch = codes[offset:offset + 200]
        request_count += 1
        try:
            payload = client.prices(batch)
            rows = _records(payload)
            raw_response_row_count += len(rows)
            batch_matched: set[str] = set()
            batch_unmatched = 0
            if not rows:
                raise RuntimeError("토스 prices 응답의 result 배열을 찾지 못했습니다.")
            for row in rows:
                code = str(row.get("symbol") or row.get("stockCode") or row.get("code") or "").strip()
                if code.isdigit():
                    code = code.zfill(6)
                if code not in stocks:
                    batch_unmatched += 1
                    unmatched_code_count += 1
                    if len(unmatched_code_samples) < 20 and code:
                        unmatched_code_samples.append(code)
                    continue
                batch_matched.add(code)
                quotes[code] = {
                    "stk_cd": code,
                    "stk_nm": str(row.get("name") or row.get("stockName") or stocks[code]),
                    "cur_prc": row.get("lastPrice"),
                    "change_pct": _change_percent(row, row.get("lastPrice")),
                    "timestamp": row.get("timestamp"),
                    "currency": row.get("currency", "KRW"),
                    "status": "ok" if row.get("lastPrice") not in (None, "") else "missing_price",
                }
            batch_diagnostics.append({
                "batch_index": request_count,
                "requested_count": len(batch),
                "raw_response_row_count": len(rows),
                "matched_symbol_count": len(batch_matched),
                "missing_requested_count": len(set(batch) - batch_matched),
                "unmatched_response_row_count": batch_unmatched,
                "error": None,
            })
        except Exception as exc:
            errors.extend({"stk_cd": code, "stk_nm": stocks.get(code, ""), "error": str(exc)} for code in batch)
            batch_diagnostics.append({
                "batch_index": request_count,
                "requested_count": len(batch),
                "raw_response_row_count": 0,
                "matched_symbol_count": 0,
                "missing_requested_count": len(batch),
                "unmatched_response_row_count": 0,
                "error": str(exc),
            })
        if progress_callback:
            progress_callback(min(offset + len(batch), len(codes)), len(codes), len(quotes), len(errors))

    error_codes = {item["stk_cd"] for item in errors}
    missing_symbols = []
    for code in codes:
        if code not in quotes and code not in error_codes:
            errors.append({"stk_cd": code, "stk_nm": stocks.get(code, ""), "error": "토스 응답에서 종목을 찾지 못함"})
            missing_symbols.append(code)
    if progress_callback and codes:
        progress_callback(len(codes), len(codes), len(quotes), len(errors))

    collected_dt = datetime.now().astimezone()
    collected = collected_dt.isoformat(timespec="seconds")
    for quote in quotes.values():
        quote.update(quote_timestamp_diagnostic(quote.get("timestamp"), collected_dt))
    freshness = summarize_quote_freshness(quotes)
    missing_price_symbols = [code for code, item in quotes.items() if _number(item.get("cur_prc")) is None]
    missing_timestamp_symbols = [code for code, item in quotes.items() if not item.get("timestamp")]
    valid_quote_symbols = [
        code for code, item in quotes.items()
        if _number(item.get("cur_prc")) is not None and bool(item.get("timestamp"))
    ]
    diagnostic = {
        "requested_symbol_count": len(codes),
        "raw_response_row_count": raw_response_row_count,
        "matched_symbol_count": len(quotes),
        "valid_price_and_timestamp_count": len(valid_quote_symbols),
        "missing_price_count": len(missing_price_symbols),
        "missing_timestamp_count": len(missing_timestamp_symbols),
        "missing_both_count": len(set(missing_price_symbols) & set(missing_timestamp_symbols)),
        "not_matched_count": len(missing_symbols),
        "request_error_count": sum(1 for item in errors if item.get("error") != "토스 응답에서 종목을 찾지 못함"),
        "unmatched_response_row_count": unmatched_code_count,
        "unmatched_response_code_samples": unmatched_code_samples,
        "missing_symbol_samples": missing_symbols[:50],
        "batch_diagnostics": batch_diagnostics,
        "count_invariant": len(codes) == len(valid_quote_symbols) + len(set(codes) - set(valid_quote_symbols)),
    }
    csv_file = None
    request_attempt_count = 0
    retry_count = 0
    request_metrics = getattr(client, "request_metrics", [])
    request_attempt_count = sum(int(item.get("request_attempt_count", 0)) for item in request_metrics)
    retry_count = sum(int(item.get("retry_count", 0)) for item in request_metrics)
    if persist:
        out = ROOT / "data" / "processed" / "toss_quotes"
        out.mkdir(parents=True, exist_ok=True)
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        fields = ["stk_cd", "stk_nm", "cur_prc", "change_pct", "timestamp", "timestamp_status", "timestamp_age_seconds", "currency", "status", "collected_at"]
        csv_path = out / f"stock_quotes_{run_id}.csv"
        with csv_path.open("w", newline="", encoding="utf-8-sig") as fp:
            writer = csv.DictWriter(fp, fieldnames=fields)
            writer.writeheader()
            for quote in quotes.values():
                writer.writerow({**quote, "collected_at": collected})
        meta = {
            "run_id": run_id, "collected_at": collected, "provider": "Toss Invest",
            "endpoint": "GET /api/v1/prices", "requested_count": len(codes),
            "request_count": request_count, "success_count": len(quotes),
            "failure_count": len(errors), "errors": errors, "quote_freshness": freshness, "diagnostics": diagnostic,
        }
        (out / f"stock_quotes_{run_id}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        csv_file = str(csv_path.relative_to(ROOT))
    if codes and not quotes:
        raise RuntimeError("토스 시세 수집 결과가 없습니다: " + (errors[0]["error"] if errors else "응답 없음"))
    print(
        f"[P2-TIMING] toss_prices={time.perf_counter()-started:.3f}s "
        f"stocks={len(codes)} success={len(quotes)} failed={len(errors)} requests={request_count}",
        flush=True,
    )
    return {
        "quotes": quotes, "collected_at": collected, "quote_freshness": freshness, "diagnostics": diagnostic,
        "success_count": len(quotes), "failure_count": len(errors),
        "errors": errors, "request_count": request_count,
        "request_attempt_count": request_attempt_count, "retry_count": retry_count,
        "elapsed_seconds": time.perf_counter() - started,
        "csv_file": csv_file,
    }
