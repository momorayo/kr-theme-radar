#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Collect the latest available KRX daily stock close (KOSPI + KOSDAQ).

Default behavior:
  python scripts/collect_krx_eod.py

Credentials:
  KRX_AUTH_KEY in the process environment or repository-root .env file.

Output (local, git-ignored):
  data/cache/krx_eod/YYYYMMDD/
    krx_eod_YYYYMMDD.csv
    kospi_raw.json
    kosdaq_raw.json
    summary.json

The KRX API provider is isolated in KRXOpenAPIClient so the endpoint can be
replaced when KRX migrates its Open API service to data.go.kr.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "https://data-dbg.krx.co.kr"
MARKETS = {
    "KOSPI": "stk_bydd_trd",
    "KOSDAQ": "ksq_bydd_trd",
    "KONEX": "knx_bydd_trd",
}
FIELDS = [
    "date", "market", "code", "name", "sector", "close", "change",
    "change_rate", "open", "high", "low", "volume", "value",
    "market_cap", "listed_shares",
]
KRX_FIELD_MAP = {
    "date": "BAS_DD",
    "code": "ISU_CD",
    "name": "ISU_NM",
    "market": "MKT_NM",
    "sector": "SECT_TP_NM",
    "close": "TDD_CLSPRC",
    "change": "CMPPREVDD_PRC",
    "change_rate": "FLUC_RT",
    "open": "TDD_OPNPRC",
    "high": "TDD_HGPRC",
    "low": "TDD_LWPRC",
    "volume": "ACC_TRDVOL",
    "value": "ACC_TRDVAL",
    "market_cap": "MKTCAP",
    "listed_shares": "LIST_SHRS",
}
NUMERIC_FIELDS = {
    "close", "change", "change_rate", "open", "high", "low",
    "volume", "value", "market_cap", "listed_shares",
}


def load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE entries without overriding process variables."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def as_number(value: Any) -> int | float | None:
    text = str(value or "").strip().replace(",", "").replace("+", "")
    if not text or text in {"-", "N/A"}:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def extract_rows(payload: Any) -> list[dict[str, Any]]:
    """Accept KRX's OutBlock_1 response and equivalent list-wrapped payloads."""
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("OutBlock_1")
        if rows is None:
            rows = payload.get("output")
        if rows is None:
            list_values = [v for v in payload.values() if isinstance(v, list)]
            rows = list_values[0] if len(list_values) == 1 else None
    else:
        rows = None
    if not isinstance(rows, list):
        raise RuntimeError(
            "KRX 응답에서 종목 배열(OutBlock_1)을 찾지 못했습니다. "
            f"응답 키: {list(payload) if isinstance(payload, dict) else type(payload).__name__}"
        )
    if any(not isinstance(row, dict) for row in rows):
        raise RuntimeError("KRX 응답의 종목 데이터 형식이 예상과 다릅니다.")
    return rows


class KRXOpenAPIClient:
    """Small provider adapter; endpoint details stay out of collection logic."""

    def __init__(self, auth_key: str, base_url: str = DEFAULT_BASE_URL,
                 timeout: int = 30) -> None:
        self.auth_key = auth_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def fetch_market(self, market: str, trade_date: str) -> tuple[list[dict[str, Any]], Any]:
        if market not in MARKETS:
            raise ValueError(f"지원하지 않는 시장: {market}")
        endpoint = f"{self.base_url}/svc/apis/sto/{MARKETS[market]}"
        url = f"{endpoint}?{urlencode({'basDd': trade_date})}"
        request = Request(
            url,
            headers={
                "AUTH_KEY": self.auth_key,
                "Accept": "application/json",
                "User-Agent": "kr-theme-radar-krx-eod/1.0",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8-sig")
                status = response.status
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"{market} HTTP {exc.code}: {body[:500]}") from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f"{market} 네트워크 오류: {exc}") from exc

        if status != 200:
            raise RuntimeError(f"{market} HTTP {status}: {body[:500]}")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{market} JSON 해석 실패: {body[:300]}") from exc

        # KRX may return an error object with HTTP 200; never treat it as an empty holiday.
        rows = extract_rows(payload)
        return rows, payload


def normalize_rows(rows: list[dict[str, Any]], market: str,
                   expected_date: str) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in rows:
        item: dict[str, Any] = {}
        for target, source_key in KRX_FIELD_MAP.items():
            value = source.get(source_key)
            if target in NUMERIC_FIELDS:
                value = as_number(value)
            elif value is not None:
                value = str(value).strip()
            item[target] = value
        item["market"] = market
        item["date"] = str(item.get("date") or expected_date).replace("-", "")
        item["code"] = str(item.get("code") or "").strip()
        item["name"] = str(item.get("name") or "").strip()
        if not item["code"] or item["close"] is None:
            continue
        if item["date"] != expected_date:
            raise RuntimeError(
                f"{market} 응답 기준일 불일치: 요청 {expected_date}, 응답 {item['date']}"
            )
        if item["code"] in seen:
            raise RuntimeError(f"{market} 중복 종목코드: {item['code']}")
        seen.add(item["code"])
        normalized.append(item)
    return normalized


def write_outputs(trade_date: str, rows: list[dict[str, Any]],
                  raw_payloads: dict[str, Any], output_root: Path) -> Path:
    output_dir = output_root / trade_date
    output_dir.mkdir(parents=True, exist_ok=True)

    csv_path = output_dir / f"krx_eod_{trade_date}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda row: (row["market"], row["code"])))

    for market, payload in raw_payloads.items():
        (output_dir / f"{market.lower()}_raw.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    summary = {
        "trade_date": trade_date,
        "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "KRX Open API",
        "markets": {
            market: sum(1 for row in rows if row["market"] == market)
            for market in ("KOSPI", "KOSDAQ")
        },
        "total_rows": len(rows),
        "csv_file": csv_path.name,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return output_dir


def collect_latest(client: KRXOpenAPIClient, output_root: Path,
                   lookback_days: int = 14, include_konex: bool = False,
                   start_date: date | None = None) -> Path:
    """Find the latest date with non-empty KOSPI and KOSDAQ data."""
    current = start_date or datetime.now().date()
    errors: list[str] = []

    for offset in range(lookback_days + 1):
        candidate = current - timedelta(days=offset)
        trade_date = candidate.strftime("%Y%m%d")
        raw_payloads: dict[str, Any] = {}
        all_rows: list[dict[str, Any]] = []
        valid_date = True

        for market in ("KOSPI", "KOSDAQ"):
            try:
                raw, payload = client.fetch_market(market, trade_date)
                rows = normalize_rows(raw, market, trade_date)
                if not rows:
                    valid_date = False
                    errors.append(f"{trade_date} {market}: 데이터 없음")
                    break
                raw_payloads[market] = payload
                all_rows.extend(rows)
                time.sleep(0.25)
            except Exception as exc:
                valid_date = False
                errors.append(f"{trade_date} {market}: {exc}")
                break

        if not valid_date:
            continue

        if include_konex:
            try:
                raw, payload = client.fetch_market("KONEX", trade_date)
                konex_rows = normalize_rows(raw, "KONEX", trade_date)
                if konex_rows:
                    raw_payloads["KONEX"] = payload
                    all_rows.extend(konex_rows)
                else:
                    errors.append(f"{trade_date} KONEX: 데이터 없음(선택 수집)")
            except Exception as exc:
                # KONEX is optional because its API authorization may differ by account.
                errors.append(f"{trade_date} KONEX 선택 수집 실패: {exc}")

        return write_outputs(trade_date, all_rows, raw_payloads, output_root)

    details = "\n".join(errors[-12:])
    raise RuntimeError(
        f"최근 {lookback_days + 1}일 안에 KOSPI·KOSDAQ 모두 데이터가 있는 날짜를 "
        f"찾지 못했습니다.\n{details}"
    )


def self_test() -> None:
    sample = {
        "OutBlock_1": [{
            "BAS_DD": "20261228", "ISU_CD": "005930", "ISU_NM": "삼성전자",
            "MKT_NM": "KOSPI", "SECT_TP_NM": "", "TDD_CLSPRC": "179,100",
            "CMPPREVDD_PRC": "1,200", "FLUC_RT": "0.67", "TDD_OPNPRC": "178,000",
            "TDD_HGPRC": "180,000", "TDD_LWPRC": "177,500",
            "ACC_TRDVOL": "10,000", "ACC_TRDVAL": "1,791,000,000",
            "MKTCAP": "1,000,000", "LIST_SHRS": "5,000",
        }]
    }
    rows = normalize_rows(extract_rows(sample), "KOSPI", "20261228")
    assert len(rows) == 1
    assert rows[0]["code"] == "005930"
    assert rows[0]["close"] == 179100
    assert rows[0]["change_rate"] == 0.67
    assert extract_rows({"OutBlock_1": []}) == []
    print("SELF-TEST PASS: response parsing, normalization, numeric conversion")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="최신 KRX 정규장 종가 자동 수집 (KOSPI + KOSDAQ)"
    )
    parser.add_argument("--date", help="특정 기준일 YYYYMMDD (미지정 시 최신 거래일 자동 탐색)")
    parser.add_argument("--lookback-days", type=int, default=14,
                        help="최신 거래일 탐색 범위(기본 14일)")
    parser.add_argument("--include-konex", action="store_true",
                        help="KONEX도 선택 수집 (권한 오류는 전체 수집 실패로 처리하지 않음)")
    parser.add_argument("--base-url", default=os.getenv("KRX_API_BASE_URL", DEFAULT_BASE_URL),
                        help="KRX API base URL")
    parser.add_argument("--self-test", action="store_true", help="외부 API 없는 파서 자체 테스트")
    args = parser.parse_args()

    if args.self_test:
        self_test()
        return 0
    if args.lookback_days < 0 or args.lookback_days > 60:
        parser.error("--lookback-days는 0~60 범위여야 합니다.")
    start_date = None
    if args.date:
        try:
            start_date = datetime.strptime(args.date, "%Y%m%d").date()
        except ValueError:
            parser.error("--date 형식은 YYYYMMDD여야 합니다.")

    load_dotenv(ROOT / ".env")
    auth_key = os.getenv("KRX_AUTH_KEY", "").strip()
    if not auth_key:
        print("오류: KRX_AUTH_KEY가 환경변수 또는 프로젝트 루트 .env에 없습니다.", file=sys.stderr)
        return 2

    client = KRXOpenAPIClient(auth_key=auth_key, base_url=args.base_url)
    output_root = ROOT / "data" / "cache" / "krx_eod"
    try:
        output_dir = collect_latest(
            client, output_root,
            lookback_days=args.lookback_days,
            include_konex=args.include_konex,
            start_date=start_date,
        )
    except Exception as exc:
        print(f"수집 실패: {exc}", file=sys.stderr)
        return 1

    summary = json.loads((output_dir / "summary.json").read_text(encoding="utf-8"))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"저장 위치: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
