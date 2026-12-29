#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Kiwoom Open API+ local master GetMasterLastPrice benchmark.

This is an isolated diagnostic. It does not modify P1/P2/P3 or call REST/TR APIs.
Requires Windows, the Kiwoom Open API+ OCX installed/registered, and a compatible
Python + PyQt5 QAxContainer architecture.
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import json
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

PROGID = "KHOPENAPI.KHOpenAPICtrl.1"


def parse_args() -> argparse.Namespace:
    here = Path(__file__).resolve().parent
    candidates = [here / "universe_20261221.csv", here / "universe_20261221(1).csv"]
    default_universe = next((p for p in candidates if p.exists()), candidates[0])
    parser = argparse.ArgumentParser(description="Kiwoom GetMasterLastPrice local-master test")
    parser.add_argument("--universe", type=Path, default=default_universe,
                        help="CSV with columns symbol,name (default: adjacent universe_20261221.csv)")
    parser.add_argument("--limit", type=int, default=10,
                        help="number of rows to test; use 10, 100, or 0 for all (default: 10)")
    parser.add_argument("--login-timeout", type=int, default=180,
                        help="login wait timeout in seconds (default: 180)")
    return parser.parse_args()


def load_universe(path: Path, limit: int) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(
            f"유니버스 CSV를 찾을 수 없습니다: {path}\n"
            "스크립트와 같은 폴더에 universe_20261221.csv를 두거나 --universe 경로를 지정하세요."
        )
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "symbol" not in reader.fieldnames:
            raise ValueError("CSV 헤더에 symbol 컬럼이 필요합니다. (예: symbol,name)")
        for row in reader:
            code = str(row.get("symbol", "")).strip()
            if not code:
                continue
            code = code.zfill(6)
            if len(code) != 6 or not code.isdigit() or code in seen:
                continue
            seen.add(code)
            rows.append({"symbol": code, "name": str(row.get("name", "")).strip()})
    if limit > 0:
        rows = rows[:limit]
    if not rows:
        raise ValueError("조회할 종목이 없습니다.")
    return rows


def build_kiwoom_client_class(QAxWidget, QEventLoop, QTimer):
    class KiwoomMasterClient(QAxWidget):
        def __init__(self, login_timeout: int):
            super().__init__()
            self.setControl(PROGID)
            if not self.isNull():
                pass
            else:
                raise RuntimeError(
                    f"키움 OCX 생성 실패: {PROGID}\n"
                    "Open API+ 설치/등록 상태와 Python/OCX 비트수 호환을 확인하세요."
                )
            self._login_loop = QEventLoop()
            self._login_timer = QTimer()
            self._login_timer.setSingleShot(True)
            self._login_error: int | None = None
            self._login_timed_out = False
            self.OnEventConnect.connect(self._on_event_connect)
            self._login_timer.timeout.connect(self._on_login_timeout)
            self._login_timeout_ms = max(1, login_timeout) * 1000

        def _on_event_connect(self, err_code: int) -> None:
            self._login_error = int(err_code)
            if self._login_loop.isRunning():
                self._login_loop.quit()

        def _on_login_timeout(self) -> None:
            self._login_timed_out = True
            if self._login_loop.isRunning():
                self._login_loop.quit()

        def login(self) -> None:
            state = int(self.dynamicCall("GetConnectState()"))
            if state == 1:
                return
            self._login_timer.start(self._login_timeout_ms)
            self.dynamicCall("CommConnect()")
            if self._login_error is None and not self._login_timed_out:
                self._login_loop.exec_()
            self._login_timer.stop()
            if self._login_timed_out:
                raise TimeoutError("키움 로그인 대기 시간이 초과됐습니다.")
            if self._login_error != 0:
                raise RuntimeError(f"키움 로그인 실패: OnEventConnect err_code={self._login_error}")
            if int(self.dynamicCall("GetConnectState()")) != 1:
                raise RuntimeError("로그인 이벤트는 성공했지만 GetConnectState()가 연결 상태가 아닙니다.")

        def get_master_last_price(self, code: str) -> str:
            value = self.dynamicCall("GetMasterLastPrice(QString)", code)
            return str(value).strip() if value is not None else ""
    return KiwoomMasterClient


def main() -> int:
    args = parse_args()
    started_at = datetime.now().astimezone()
    run_id = started_at.strftime("%Y%m%d_%H%M%S")
    out_dir = Path(__file__).resolve().parent / f"kiwoom_master_test_{run_id}"
    out_dir.mkdir(parents=True, exist_ok=False)

    try:
        universe = load_universe(args.universe, args.limit)
    except Exception as exc:
        print(f"[ERROR] {exc}")
        return 2

    python_bits = ctypes.sizeof(ctypes.c_void_p) * 8
    print("=" * 68)
    print("KIWOOM OPEN API+ MASTER LAST PRICE TEST")
    print(f"Python          : {sys.version.split()[0]} ({python_bits}-bit)")
    print(f"Platform        : {platform.platform()}")
    print(f"OCX ProgID      : {PROGID}")
    print(f"Universe        : {args.universe}")
    print(f"Target symbols  : {len(universe):,}")
    print(f"Output          : {out_dir}")
    print("Mode            : local master function; no TR pacing/sleep")
    print("=" * 68)

    try:
        from PyQt5.QtCore import QEventLoop, QTimer
        from PyQt5.QAxContainer import QAxWidget
        from PyQt5.QtWidgets import QApplication
    except Exception as exc:
        print("[ERROR] PyQt5 QAxContainer를 불러오지 못했습니다.")
        print(f"        {type(exc).__name__}: {exc}")
        print("        Windows용 PyQt5와 Kiwoom Open API+ OCX 설치/비트수 호환을 확인하세요.")
        return 2

    KiwoomMasterClient = build_kiwoom_client_class(QAxWidget, QEventLoop, QTimer)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    try:
        client = KiwoomMasterClient(args.login_timeout)
        print("[INFO] 키움 로그인 창을 확인하세요.")
        client.login()
        print("[OK] 로그인 및 연결 확인 완료")
    except Exception as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}")
        return 3

    rows_out: list[dict[str, object]] = []
    call_times_ms: list[float] = []
    run_started = time.perf_counter()
    for idx, item in enumerate(universe, start=1):
        t0 = time.perf_counter()
        error = ""
        raw = ""
        price: int | None = None
        try:
            raw = client.get_master_last_price(item["symbol"])
            normalized = raw.replace(",", "").strip()
            if normalized:
                price = int(normalized)
            if price is None or price <= 0:
                error = "EMPTY_OR_NONPOSITIVE_PRICE"
        except Exception as exc:
            error = f"EXCEPTION:{type(exc).__name__}:{exc}"
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        call_times_ms.append(elapsed_ms)
        rows_out.append({
            "symbol": item["symbol"],
            "name": item["name"],
            "master_last_price_raw": raw,
            "master_last_price": price if price is not None else "",
            "status": "OK" if not error else error,
            "call_elapsed_ms": round(elapsed_ms, 3),
        })
        if idx % 100 == 0 or idx == len(universe):
            print(f"[{idx:>5}/{len(universe)}] processed | elapsed={(time.perf_counter()-run_started):.3f}s")
            app.processEvents()

    elapsed_total = time.perf_counter() - run_started
    finished_at = datetime.now().astimezone()
    csv_path = out_dir / f"kiwoom_master_last_price_{run_id}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "symbol", "name", "master_last_price_raw", "master_last_price", "status", "call_elapsed_ms"
        ])
        writer.writeheader()
        writer.writerows(rows_out)

    ok_count = sum(1 for r in rows_out if r["status"] == "OK")
    summary = {
        "run_id": run_id,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "universe_file": str(args.universe.resolve()),
        "target_symbol_count": len(universe),
        "request_count": len(rows_out),
        "valid_price_count": ok_count,
        "valid_price_pct": round(ok_count / len(rows_out) * 100.0, 4),
        "elapsed_seconds": round(elapsed_total, 6),
        "throughput_symbols_per_second": round(len(rows_out) / elapsed_total, 4) if elapsed_total else None,
        "call_elapsed_ms_max": round(max(call_times_ms), 3) if call_times_ms else None,
        "call_elapsed_ms_avg": round(sum(call_times_ms) / len(call_times_ms), 3) if call_times_ms else None,
        "python_bits": python_bits,
        "platform": platform.platform(),
        "ocx_progid": PROGID,
        "method": "GetMasterLastPrice",
        "method_semantics": "Kiwoom Open API+ developer guide describes this as previous-day price (전일가).",
        "important_limitations": [
            "This is a local-master lookup, not a historical daily-bar query.",
            "The returned previous-day price must be checked against the intended target trading date.",
            "This method does not provide OHLCV fields.",
            "Results are not proof of KRX-only scope until compared with the project's KRX reference data."
        ],
        "output_csv": str(csv_path.resolve()),
    }
    summary_path = out_dir / f"summary_{run_id}.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 68)
    print(f"DONE: {ok_count:,}/{len(rows_out):,} valid ({summary['valid_price_pct']}%)")
    print(f"Elapsed: {elapsed_total:.3f}s | Throughput: {summary['throughput_symbols_per_second']} symbols/s")
    print(f"CSV    : {csv_path}")
    print(f"Summary: {summary_path}")
    print("주의: 전일가가 목표 기준일 종가와 일치하는지 반드시 별도 대조해야 합니다.")
    print("=" * 68)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
