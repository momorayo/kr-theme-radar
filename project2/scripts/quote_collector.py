from __future__ import annotations
import csv, json, time
from datetime import datetime
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
from toss_client import TossClient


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


def collect_quotes(stocks: dict[str, str]) -> dict[str, Any]:
    """Fetch current prices only for constituents of the selected top themes."""
    started = time.perf_counter()
    client = TossClient()
    codes = list(stocks)
    quotes: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []
    request_count = 0
    for offset in range(0, len(codes), 200):
        batch = codes[offset:offset + 200]
        request_count += 1
        try:
            payload = client.prices(batch)
            rows = _records(payload)
            if not rows:
                raise RuntimeError("토스 prices 응답의 result 배열을 찾지 못했습니다.")
            for row in rows:
                code = str(row.get("symbol") or row.get("stockCode") or row.get("code") or "").strip()
                if code.isdigit():
                    code = code.zfill(6)
                if code not in stocks:
                    continue
                quotes[code] = {
                    "stk_cd": code,
                    "stk_nm": str(row.get("name") or row.get("stockName") or stocks[code]),
                    "cur_prc": row.get("lastPrice"),
                    "timestamp": row.get("timestamp"),
                    "currency": row.get("currency", "KRW"),
                    "status": "ok" if row.get("lastPrice") not in (None, "") else "missing_price",
                }
        except Exception as exc:
            errors.extend({"stk_cd": code, "stk_nm": stocks.get(code, ""), "error": str(exc)} for code in batch)

    for code in codes:
        if code not in quotes and not any(e["stk_cd"] == code for e in errors):
            errors.append({"stk_cd": code, "stk_nm": stocks.get(code, ""), "error": "토스 응답에서 종목을 찾지 못함"})

    collected = datetime.now().astimezone().isoformat(timespec="seconds")
    out = ROOT / "data" / "processed" / "toss_quotes"
    out.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    fields = ["stk_cd", "stk_nm", "cur_prc", "timestamp", "currency", "status", "collected_at"]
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
        "failure_count": len(errors), "errors": errors,
    }
    (out / f"stock_quotes_{run_id}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if codes and not quotes:
        raise RuntimeError("토스 시세 수집 결과가 없습니다: " + (errors[0]["error"] if errors else "응답 없음"))
    print(
        f"[P2-TIMING] toss_prices={time.perf_counter()-started:.3f}s "
        f"stocks={len(codes)} success={len(quotes)} failed={len(errors)} requests={request_count}",
        flush=True,
    )
    return {
        "quotes": quotes, "collected_at": collected,
        "success_count": len(quotes), "failure_count": len(errors),
        "errors": errors, "request_count": request_count,
        "csv_file": str(csv_path.relative_to(ROOT)),
    }
