from __future__ import annotations

"""Compare t8451 daily-candle row counts for qrycnt=5 and qrycnt=10.

Makes exactly two sequential calls for one symbol, with conservative spacing.
Does not change the P2 production collector.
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare LS t8451 qrycnt=5 vs 10 for one symbol.")
    parser.add_argument("--symbol", default="005930", help="6-character stock code (default: 005930)")
    parser.add_argument("--interval", type=float, default=1.05, help="minimum seconds between calls; must be >= 1.0")
    parser.add_argument("--days-back", type=int, default=30)
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    if len(args.symbol) != 6 or not args.symbol.isalnum():
        parser.error("--symbol must be a 6-character alphanumeric code")
    if args.interval < 1.0:
        parser.error("--interval must be >= 1.0")

    client = LSQuoteClient(timeout_seconds=20)
    calls: list[dict[str, Any]] = []
    timings: list[float] = []
    stopped_reason = None
    today = date.today()

    try:
        for index, count in enumerate((5, 10)):
            if index:
                time.sleep(args.interval)

            body = {
                "t8451InBlock": {
                    "shcode": args.symbol,
                    "gubun": "2",
                    "qrycnt": count,
                    "sdate": (today - timedelta(days=args.days_back)).strftime("%Y%m%d"),
                    "edate": today.strftime("%Y%m%d"),
                    "comp_yn": "N",
                    "sujung": "N",
                    "exchgubun": "K",
                }
            }
            started = time.perf_counter()
            item: dict[str, Any] = {"requested_qrycnt": count, "request_body": body}
            try:
                response = client.session.post(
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

                rows = data.get("t8451OutBlock1") if isinstance(data, dict) else None
                rsp_cd = data.get("rsp_cd") if isinstance(data, dict) else None
                item["rsp_cd"] = rsp_cd
                item["rsp_msg"] = data.get("rsp_msg") if isinstance(data, dict) else None
                item["row_count"] = len(rows) if isinstance(rows, list) else 0
                item["first_date"] = rows[0].get("date") if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
                item["last_date"] = rows[-1].get("date") if isinstance(rows, list) and rows and isinstance(rows[-1], dict) else None
                item["success"] = response.status_code < 400 and rsp_cd == "00000" and isinstance(rows, list) and bool(rows)
                calls.append(item)

                print(f"[{index + 1}/2] qrycnt={count}: HTTP {response.status_code}, {elapsed_ms:.0f} ms, rsp_cd={rsp_cd!r}, rows={item['row_count']}, success={item['success']}")

                if response.status_code == 429:
                    stopped_reason = "HTTP_429"
                elif rsp_cd == "IGW00201":
                    stopped_reason = "RATE_LIMIT_IGW00201"
                elif response.status_code >= 400:
                    stopped_reason = f"HTTP_{response.status_code}"
                elif rsp_cd != "00000":
                    stopped_reason = f"APPLICATION_ERROR_{rsp_cd or 'UNKNOWN'}"
                elif not item["success"]:
                    stopped_reason = "EMPTY_OUTBLOCK1"
                if stopped_reason:
                    print(f"Stopping immediately: {stopped_reason}", file=sys.stderr)
                    break
            except Exception as exc:
                item["success"] = False
                item["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
                calls.append(item)
                stopped_reason = "REQUEST_EXCEPTION"
                print(f"Request failed: {item['error']}", file=sys.stderr)
                break
    finally:
        client.close()

    output = Path(args.output) if args.output else ROOT / "benchmarks" / f"t8451_qrycnt_compare_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "diagnostic": "LS t8451 qrycnt comparison",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "symbol": args.symbol,
        "interval_seconds": args.interval,
        "days_back": args.days_back,
        "calls": calls,
        "summary": {
            "calls_attempted": len(calls),
            "successful_calls": sum(1 for x in calls if x.get("success")),
            "stopped_reason": stopped_reason,
            "elapsed_ms": timings,
        },
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved diagnostic output: {output}")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if len(calls) == 2 and all(x.get("success") for x in calls) else 1


if __name__ == "__main__":
    raise SystemExit(main())
