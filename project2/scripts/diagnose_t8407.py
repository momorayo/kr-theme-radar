from __future__ import annotations

"""Compare LS t8407 batch quote fields with a saved KRX EOD CSV.

This is a read-only diagnostic. It does not modify P2 production code or the
KRX reference file. One t8407 request is used for up to 50 symbols.
"""

import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project2" / "scripts"))

from ls_quote_client import LSQuoteClient  # noqa: E402


DEFAULT_SYMBOLS = [
    "005930", "000660", "373220", "207940", "005380",
    "000270", "105560", "035420", "035720", "005490",
    "068270", "012450", "267260", "034020", "028260",
    "247540", "086520", "196170", "028300", "277810",
    "035900", "041510", "293490", "263750", "058470",
    "403870", "240810", "009150", "006400", "034730",
]


def number(value: Any) -> float | None:
    if value is None:
        return None
    raw = str(value).strip().replace(",", "").replace("+", "")
    if not raw or raw in {"-", "N/A"}:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def load_krx(path: Path) -> tuple[dict[str, dict[str, str]], str]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"KRX CSV has no header: {path}")
        required = {"code", "close"}
        missing = required.difference(reader.fieldnames)
        if missing:
            raise ValueError(
                f"KRX CSV missing columns {sorted(missing)}; "
                f"available columns: {reader.fieldnames}"
            )
        rows: dict[str, dict[str, str]] = {}
        dates: set[str] = set()
        for row in reader:
            code = str(row.get("code") or "").strip().zfill(6)
            if not code:
                continue
            rows[code] = row
            if row.get("date"):
                dates.add(str(row["date"]).strip())
    if len(dates) > 1:
        raise ValueError(f"KRX CSV contains multiple trade dates: {sorted(dates)}")
    trade_date = next(iter(dates), "unknown")
    return rows, trade_date


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate LS t8407 jnilclose against KRX official EOD close."
    )
    parser.add_argument("--symbols", nargs="+", default=DEFAULT_SYMBOLS)
    parser.add_argument(
        "--krx-csv",
        default="data/cache/krx_eod/20261228/krx_eod_20261228.csv",
        help="normalized KRX EOD CSV (default: 2026-12-28 collector output)",
    )
    parser.add_argument("--output", default="")
    parser.add_argument("--interval", type=float, default=0.25)
    args = parser.parse_args()

    symbols = list(dict.fromkeys(s.strip().upper() for s in args.symbols))
    if not symbols or len(symbols) > 50:
        parser.error("provide between 1 and 50 unique symbols per diagnostic run")
    if args.interval < 0.2:
        parser.error("--interval must be >= 0.2 seconds (t8407: 5 req/sec)")

    krx_path = Path(args.krx_csv)
    if not krx_path.is_absolute():
        krx_path = ROOT / krx_path
    if not krx_path.is_file():
        parser.error(f"KRX CSV not found: {krx_path}")

    krx_rows, trade_date = load_krx(krx_path)
    client = LSQuoteClient(timeout_seconds=20)
    started = time.perf_counter()
    request_error = None
    response_meta: dict[str, Any] = {}
    comparisons: list[dict[str, Any]] = []
    try:
        client.rate_limiter.interval = max(client.rate_limiter.interval, args.interval)
        response = client.session.post(
            client.rest_host + "/stock/market-data",
            headers={
                "content-type": "application/json; charset=UTF-8",
                "authorization": f"Bearer {client._token}",
                "tr_cd": "t8407",
                "tr_cont": "N",
                "tr_cont_key": "",
            },
            json={"t8407InBlock": {"nrec": len(symbols), "shcode": "".join(symbols)}},
            timeout=20,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        response_meta["http_status"] = response.status_code
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise RuntimeError("LS t8407 response is not a JSON object")
        response_meta["rsp_cd"] = body.get("rsp_cd")
        response_meta["rsp_msg"] = body.get("rsp_msg")
        if body.get("rsp_cd") not in (None, "00000"):
            raise RuntimeError(
                f"LS application error {body.get('rsp_cd')}: {body.get('rsp_msg')}"
            )
        response_rows = body.get("t8407OutBlock1")
        if not isinstance(response_rows, list):
            raise RuntimeError("LS response missing t8407OutBlock1 array")

        by_code = {
            str(item.get("shcode") or "").strip().upper(): item
            for item in response_rows
            if isinstance(item, dict) and item.get("shcode")
        }
        for symbol in symbols:
            item = by_code.get(symbol)
            krx = krx_rows.get(symbol)
            ls_close = number(item.get("jnilclose")) if item else None
            krx_close = number(krx.get("close")) if krx else None
            ls_price = number(item.get("price")) if item else None
            ls_diff = number(item.get("diff")) if item else None
            krx_change_rate = number(krx.get("change_rate")) if krx else None
            delta = (
                round(ls_close - krx_close, 4)
                if ls_close is not None and krx_close is not None
                else None
            )
            comparisons.append({
                "code": symbol,
                "name": (item or {}).get("hname") or (krx or {}).get("name"),
                "ls_price": ls_price,
                "ls_jnilclose": ls_close,
                "krx_close": krx_close,
                "close_diff": delta,
                "close_match": delta == 0 if delta is not None else None,
                "ls_diff": ls_diff,
                "krx_change_rate": krx_change_rate,
                "ls_return_match": (
                    round(ls_diff - krx_change_rate, 4) == 0
                    if ls_diff is not None and krx_change_rate is not None
                    else None
                ),
                "returned_by_ls": item is not None,
                "found_in_krx": krx is not None,
            })

    except Exception as exc:
        request_error = f"{type(exc).__name__}: {str(exc)[:500]}"
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    finally:
        client.close()

    matched = sum(x["close_match"] is True for x in comparisons)
    compared = sum(x["close_match"] is not None for x in comparisons)
    returned = sum(x["returned_by_ls"] for x in comparisons)
    result = {
        "diagnostic": "LS t8407 jnilclose vs KRX EOD",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "krx_trade_date": trade_date,
        "krx_csv": str(krx_path),
        "request": {
            "tr_cd": "t8407",
            "path": "/stock/market-data",
            "symbols_requested": symbols,
            "requested_count": len(symbols),
            "interval_seconds": args.interval,
        },
        "response": {
            **response_meta,
            "elapsed_ms": elapsed_ms,
            "request_error": request_error,
            "rows_returned": returned,
        },
        "summary": {
            "symbols_requested": len(symbols),
            "symbols_returned": returned,
            "krx_rows_found": sum(x["found_in_krx"] for x in comparisons),
            "comparable": compared,
            "jnilclose_matches": matched,
            "jnilclose_mismatches": compared - matched,
            "match_rate_pct": round(matched / compared * 100, 2) if compared else None,
            "missing_ls": [x["code"] for x in comparisons if not x["returned_by_ls"]],
            "missing_krx": [x["code"] for x in comparisons if not x["found_in_krx"]],
        },
        "comparisons": comparisons,
    }

    output = Path(args.output) if args.output else (
        ROOT / "benchmarks" /
        f"t8407_krx_comparison_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"KRX trade date: {trade_date}")
    print(
        f"t8407: HTTP {response_meta.get('http_status')} / "
        f"rsp_cd={response_meta.get('rsp_cd')} / {elapsed_ms:.0f} ms"
    )
    print(
        f"close match: {matched}/{compared} "
        f"({result['summary']['match_rate_pct']}%)"
    )
    print(f"saved: {output}")
    if request_error:
        print(f"ERROR: {request_error}", file=sys.stderr)
        return 1
    return 0 if compared else 1


if __name__ == "__main__":
    raise SystemExit(main())
