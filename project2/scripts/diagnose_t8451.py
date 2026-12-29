from __future__ import annotations

"""Small, sequential live diagnostic for LS t8451 (KRX daily candles).

Uses the existing project .env via ls_quote_client. Never prints credentials.
Default spacing is deliberately conservative (1.05s). Stops on HTTP 429,
LS transaction-limit errors, or any application-level response error.
"""

import argparse
import json
import sys
import time
from datetime import date, timedelta, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project2" / "scripts"))

from ls_quote_client import LSQuoteClient  # noqa: E402


DEFAULT_SYMBOLS = ["005930", "000660", "035420", "035720", "005380"]
RATE_LIMIT_CODES = {"IGW00201"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate LS t8451 KRX daily-chart response and conservative request spacing.")
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS, help="6-character stock codes (default: 5 large-cap examples)")
    parser.add_argument("--interval", type=float, default=1.05, help="minimum seconds between calls; default 1.05")
    parser.add_argument("--count", type=int, default=5, help="daily rows requested per symbol (default: 5)")
    parser.add_argument("--days-back", type=int, default=30, help="start-date lookback (default: 30)")
    parser.add_argument("--output", default="", help="optional output JSON path")
    args = parser.parse_args()

    if args.interval < 1.0:
        parser.error("--interval must be >= 1.0; do not probe below the conservative 1 req/sec interval")
    if not 1 <= args.count <= 500:
        parser.error("--count must be between 1 and 500")
    symbols = list(dict.fromkeys(s.strip() for s in args.symbols))
    if not symbols or any(len(s) != 6 or not s.isalnum() for s in symbols):
        parser.error("every symbol must be a 6-character alphanumeric code")

    client = LSQuoteClient(timeout_seconds=20)
    session = client.session
    today = date.today()
    payloads: list[dict[str, Any]] = []
    timings: list[float] = []
    last_start = 0.0
    stopped_reason = ""
    successful_calls = 0

    try:
        for index, symbol in enumerate(symbols):
            if last_start:
                wait = max(0.0, args.interval - (time.perf_counter() - last_start))
                if wait:
                    time.sleep(wait)
            last_start = time.perf_counter()
            body = {
                "t8451InBlock": {
                    "shcode": symbol,
                    "gubun": "2",
                    "qrycnt": args.count,
                    "sdate": (today - timedelta(days=args.days_back)).strftime("%Y%m%d"),
                    "edate": today.strftime("%Y%m%d"),
                    "comp_yn": "N",
                    "sujung": "N",
                    "exchgubun": "K",
                }
            }
            started = time.perf_counter()
            item: dict[str, Any] = {"symbol": symbol, "request_body": body}
            try:
                response = session.post(
                    client.rest_host + "/stock/chart",
                    headers={
                        "content-type": "application/json; charset=UTF-8",
                        "authorization": f"Bearer {client._token}",
                        "tr_cd": "t8451",
                        "tr_cont": "N",
                        "tr_cont_key": "",
                    },
                    json=body,
                    timeout=20,
                )
                elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
                timings.append(elapsed_ms)
                item.update({"http_status": response.status_code, "elapsed_ms": elapsed_ms})
                try:
                    data = response.json()
                except ValueError:
                    data = {"_non_json_body": response.text[:2000]}
                item["response"] = data

                out_block1 = None
                if isinstance(data, dict):
                    item["top_level_keys"] = list(data.keys())
                    for key, value in data.items():
                        if key.endswith("OutBlock") and isinstance(value, dict):
                            item[f"{key}_keys"] = list(value.keys())
                        elif key.endswith("OutBlock1") and isinstance(value, list):
                            out_block1 = value
                            item[f"{key}_count"] = len(value)
                            item[f"{key}_first_row_keys"] = list(value[0].keys()) if value and isinstance(value[0], dict) else []
                            item[f"{key}_first_row"] = value[0] if value and isinstance(value[0], dict) else None

                rsp_cd = data.get("rsp_cd") if isinstance(data, dict) else None
                rsp_msg = data.get("rsp_msg") if isinstance(data, dict) else None
                item["rsp_cd"] = rsp_cd
                item["rsp_msg"] = rsp_msg

                # LS returns a descriptive rsp_msg on successful responses too.
                # Treat the response code as authoritative; require actual candle rows.
                app_error = rsp_cd != "00000"
                has_rows = isinstance(out_block1, list) and len(out_block1) > 0
                is_success = response.status_code < 400 and not app_error and has_rows
                item["success"] = is_success
                payloads.append(item)

                print(
                    f"[{index + 1}/{len(symbols)}] {symbol}: HTTP {response.status_code}, "
                    f"{elapsed_ms:.0f} ms, rsp_cd={rsp_cd!r}, rows={len(out_block1) if isinstance(out_block1, list) else 0}, "
                    f"success={is_success}"
                )

                if response.status_code == 429:
                    stopped_reason = "HTTP_429"
                elif rsp_cd in RATE_LIMIT_CODES:
                    stopped_reason = f"RATE_LIMIT_{rsp_cd}"
                elif response.status_code >= 400:
                    stopped_reason = f"HTTP_{response.status_code}"
                elif app_error:
                    stopped_reason = f"APPLICATION_ERROR_{rsp_cd or 'UNKNOWN'}"
                elif not has_rows:
                    stopped_reason = "EMPTY_OUTBLOCK1"

                if stopped_reason:
                    print(f"Stopping immediately: {stopped_reason}", file=sys.stderr)
                    break

                successful_calls += 1

            except Exception as exc:
                item.setdefault("error", f"{type(exc).__name__}: {str(exc)[:500]}")
                item["success"] = False
                payloads.append(item)
                stopped_reason = "REQUEST_EXCEPTION"
                print(f"[{index + 1}/{len(symbols)}] {symbol}: ERROR {item['error']}", file=sys.stderr)
                break
    finally:
        client.close()

    output = Path(args.output) if args.output else ROOT / "benchmarks" / f"t8451_diagnostic_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "diagnostic": "LS t8451 KRX daily candle",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "settings": {
            "tr_cd": "t8451", "path": "/stock/chart", "gubun": "2",
            "comp_yn": "N", "sujung": "N", "exchgubun": "K",
            "interval_seconds": args.interval, "requested_count": args.count,
            "symbols": symbols,
        },
        "summary": {
            "calls_attempted": len(payloads),
            "successful_calls": successful_calls,
            "failed_calls": len(payloads) - successful_calls,
            "http_429_seen": any(x.get("http_status") == 429 for x in payloads),
            "rate_limit_error_seen": any(x.get("rsp_cd") in RATE_LIMIT_CODES for x in payloads),
            "stopped_reason": stopped_reason or None,
            "avg_elapsed_ms": round(sum(timings) / len(timings), 2) if timings else None,
            "min_elapsed_ms": min(timings) if timings else None,
            "max_elapsed_ms": max(timings) if timings else None,
        },
        "calls": payloads,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved diagnostic output: {output}")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if successful_calls == len(payloads) and not stopped_reason else 1


if __name__ == "__main__":
    raise SystemExit(main())
