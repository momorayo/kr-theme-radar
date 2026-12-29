from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
REST_HOST = os.getenv("KIWOOM_API_HOST", "https://api.kiwoom.com").rstrip("/")
WS_URL = os.getenv("KIWOOM_WS_URL", "wss://api.kiwoom.com:10000/api/websocket")
DEFAULT_SCOPES = (10, 30, 50, 100, 120)
DEFAULT_WAIT_SECONDS = 20


def _read_credential(env_name: str, filename: str, legacy_filename: str | None = None) -> str:
    value = os.getenv(env_name, "").strip()
    if value:
        return value
    dotenv = ROOT / ".env"
    if dotenv.is_file():
        for raw in dotenv.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, item = line.split("=", 1)
            if key.strip() == env_name:
                value = item.strip().strip('"').strip("'")
                if value:
                    return value
    candidates = [ROOT / filename]
    if legacy_filename:
        candidates.append(ROOT / legacy_filename)
    for path in candidates:
        if path.is_file():
            value = path.read_text(encoding="utf-8-sig").strip()
            if value:
                return value
    raise FileNotFoundError(
        f"{env_name} 환경변수 또는 프로젝트 루트의 {filename} 파일이 필요합니다."
    )


def get_token() -> str:
    appkey = _read_credential("KIWOOM_APP_KEY", "kiwoom_appkey.txt", "30279526_appkey.txt")
    secret = _read_credential("KIWOOM_APP_SECRET", "kiwoom_secretkey.txt", "30279526_secretkey.txt")
    response = requests.post(
        REST_HOST + "/oauth2/token",
        headers={"Content-Type": "application/json;charset=UTF-8"},
        json={"grant_type": "client_credentials", "appkey": appkey, "secretkey": secret},
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    token = data.get("token")
    if not token:
        raise RuntimeError(f"토큰 발급 실패: {data.get('return_code')} / {data.get('return_msg')}")
    return token


def _quote_csv_candidates() -> list[Path]:
    # Current P2-T output first; the legacy Kiwoom folder is a compatibility fallback only.
    folders = [ROOT / "data" / "processed" / "toss_quotes", ROOT / "data" / "processed" / "project2_quotes"]
    toss_files = sorted(
        (p for p in folders[0].glob("stock_quotes_*.csv")),
        key=lambda p: p.stat().st_mtime, reverse=True,
    ) if folders[0].exists() else []
    if toss_files:
        return toss_files
    legacy_files = sorted(
        (p for p in folders[1].glob("stock_quotes_*.csv")),
        key=lambda p: p.stat().st_mtime, reverse=True,
    ) if folders[1].exists() else []
    return legacy_files


def load_latest_codes(input_csv: str | None = None) -> tuple[list[str], Path]:
    if input_csv:
        source = Path(input_csv).expanduser()
        if not source.is_absolute():
            source = ROOT / source
        if not source.is_file():
            raise FileNotFoundError(f"입력 CSV를 찾을 수 없습니다: {source}")
    else:
        candidates = _quote_csv_candidates()
        if not candidates:
            raise FileNotFoundError("P2 시세 CSV가 없습니다. 먼저 P2에서 T100 또는 전체 분석을 실행하세요.")
        source = candidates[0]

    with source.open("r", newline="", encoding="utf-8-sig") as fp:
        rows = list(csv.DictReader(fp))
    codes: list[str] = []
    for row in rows:
        raw = str(row.get("stk_cd") or row.get("symbol") or row.get("code") or "").strip()
        code = raw.zfill(6) if raw.isdigit() else raw.upper()
        if code and code not in codes:
            codes.append(code)
    if not codes:
        raise ValueError(f"CSV에서 종목코드(stk_cd)를 찾지 못했습니다: {source.name}")
    if len(codes) > 200:
        raise ValueError(f"종목 {len(codes)}개: 키움 실시간 등록 한도(200개)를 초과합니다.")
    return codes, source


def normalize_code(value: Any) -> str:
    code = str(value or "").strip().upper()
    for suffix in ("_NX", "_AL"):
        if code.endswith(suffix):
            code = code[:-len(suffix)]
            break
    return code.zfill(6) if code.isdigit() else code.upper()


def parse_real_message(msg: dict[str, Any], requested_codes: set[str], received: dict[str, dict[str, Any]]) -> None:
    if msg.get("trnm") != "REAL":
        return
    for item in msg.get("data", []):
        if item.get("type") != "0B":
            continue
        code = normalize_code(item.get("item", ""))
        values = item.get("values") or {}
        if code in requested_codes and values.get("10") not in (None, ""):
            received.setdefault(code, {
                "stk_cd": code,
                "cur_prc": values.get("10", ""),
                "pred_pre": values.get("11", ""),
                "flu_rt": values.get("12", ""),
                "trde_qty": values.get("13", ""),
                "trade_time": values.get("20", ""),
                "exchange": values.get("9081", ""),
                "received_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            })


async def run_scope(codes: list[str], token: str, wait_seconds: int, exchange: str) -> dict[str, Any]:
    try:
        import websockets
    except ImportError as exc:
        raise RuntimeError("websockets 패키지가 없습니다. install_websocket_test.bat을 먼저 실행하세요.") from exc

    requested = set(codes)
    received: dict[str, dict[str, Any]] = {}
    login_ok = False
    registration_ok = False
    first_quote_seconds = None
    started = None
    deadline = None

    print(f"[WS] connecting {WS_URL}")
    async with websockets.connect(WS_URL, open_timeout=15, close_timeout=5, ping_interval=20, ping_timeout=20) as ws:
        await ws.send(json.dumps({"trnm": "LOGIN", "token": token}, ensure_ascii=False))
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=20)
            msg = json.loads(raw)
            trnm = msg.get("trnm")
            if trnm == "PING":
                await ws.send(json.dumps(msg, ensure_ascii=False))
                continue
            if trnm == "LOGIN":
                code = msg.get("return_code")
                if str(code) != "0":
                    raise RuntimeError(f"WebSocket 로그인 실패: {code} / {msg.get('return_msg')}")
                login_ok = True
                await ws.send(json.dumps({
                    "trnm": "REG", "grp_no": "1", "refresh": "1",
                    "data": [{"item": [f"{code}_NX" if exchange == "NXT" else code for code in codes], "type": ["0B"]}],
                }, ensure_ascii=False))
                print(f"[WS] LOGIN success · REG sent items={len(codes)} type=0B exchange={exchange}")
                continue
            if trnm == "REG":
                rc = msg.get("return_code")
                if str(rc) != "0":
                    raise RuntimeError(f"실시간 등록 실패: {rc} / {msg.get('return_msg')}")
                registration_ok = True
                started = time.perf_counter()
                deadline = time.monotonic() + wait_seconds
                print("[WS] REG accepted · 수신 대기 시작")
                break

        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=min(2.0, remaining))
            except asyncio.TimeoutError:
                continue
            msg = json.loads(raw)
            if msg.get("trnm") == "PING":
                await ws.send(json.dumps(msg, ensure_ascii=False))
                continue
            before = len(received)
            parse_real_message(msg, requested, received)
            if first_quote_seconds is None and len(received) > before:
                first_quote_seconds = round(time.perf_counter() - started, 3)
            if len(received) == len(codes):
                break

    elapsed = round(time.perf_counter() - started, 3) if started is not None else None
    return {
        "requested_count": len(codes), "login_ok": login_ok, "registration_ok": registration_ok,
        "received_count": len(received), "received_ratio_pct": round(len(received) / len(codes) * 100, 2) if codes else 0,
        "missing_codes": [code for code in codes if code not in received],
        "elapsed_seconds_after_registration": elapsed, "first_quote_seconds": first_quote_seconds,
        "wait_seconds": wait_seconds, "exchange_requested": exchange, "quotes": received,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="키움 WebSocket 0B 수신 범위별 성능 테스트 (읽기 전용)")
    parser.add_argument("--scopes", default="10,30,50,100,120", help="쉼표 구분 테스트 범위 (기본: 10,30,50,100,120)")
    parser.add_argument("--wait", type=int, default=DEFAULT_WAIT_SECONDS, help="등록 승인 후 수신 대기 초 (기본: 20)")
    parser.add_argument("--input-csv", default=None, help="종목 목록 CSV 경로 (기본: 최신 P2 시세 CSV)")
    parser.add_argument("--exchange", choices=("KRX", "NXT"), default="KRX", help="시세 시장 (기본 KRX, NXT는 종목코드_NX로 등록)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    scopes = []
    for part in args.scopes.split(","):
        try:
            count = int(part.strip())
        except ValueError as exc:
            raise ValueError(f"잘못된 범위: {part}") from exc
        if count < 1 or count > 200:
            raise ValueError("테스트 범위는 1~200 사이여야 합니다.")
        if count not in scopes:
            scopes.append(count)
    if args.wait < 1 or args.wait > 300:
        raise ValueError("대기 시간은 1~300초 사이여야 합니다.")

    print("=== KIWOOM WEBSOCKET 0B SCOPE BENCHMARK (READ ONLY) ===")
    print(f"주문/매매 요청 없음 · 각 범위는 독립 연결로 측정 · exchange={args.exchange}")
    all_codes, source = load_latest_codes(args.input_csv)
    print(f"[INPUT] source={source.relative_to(ROOT) if source.is_relative_to(ROOT) else source} unique_codes={len(all_codes)}")
    # If the latest P2 CSV contains fewer codes than the largest requested scope,
    # keep all achievable scopes and replace the oversized scope with the actual
    # available unique-code count (e.g. T120 -> T117). This keeps the benchmark
    # useful without requiring another P2 run.
    available_count = len(all_codes)
    if max(scopes) > available_count:
        original_scopes = list(scopes)
        scopes = [count for count in scopes if count <= available_count]
        if available_count not in scopes:
            scopes.append(available_count)
        print(
            f"[WARN] requested scopes={original_scopes} but CSV has {available_count} unique codes; "
            f"adjusted scopes={scopes} (largest scope labeled T{available_count})"
        )

    token = get_token()
    print("[AUTH] REST access token issued")
    results = []
    for count in scopes:
        codes = all_codes[:count]
        print(f"\n===== SCOPE {count} =====")
        result = asyncio.run(run_scope(codes, token, args.wait, args.exchange))
        result["scope"] = f"T{count}"
        results.append(result)
        print(f"[RESULT] T{count} received={result['received_count']}/{count} ({result['received_ratio_pct']}%) first_quote={result['first_quote_seconds']}s wait={result['wait_seconds']}s")

    out_dir = ROOT / "data" / "processed" / "websocket_test"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    summary = {
        "tested_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider": "Kiwoom WebSocket", "real_type": "0B", "exchange": args.exchange, "source_csv": str(source),
        "scopes": results,
        "interpretation": "각 범위는 독립 WebSocket 연결로 측정했으며 주문/매매 요청은 수행하지 않았습니다.",
    }
    json_path = out_dir / f"ws_scope_benchmark_{stamp}.json"
    csv_path = out_dir / f"ws_scope_benchmark_{stamp}.csv"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=["scope", "requested_count", "login_ok", "registration_ok", "received_count", "received_ratio_pct", "first_quote_seconds", "elapsed_seconds_after_registration", "wait_seconds"])
        writer.writeheader()
        for item in results:
            writer.writerow({k: item.get(k) for k in writer.fieldnames})
    detail_csv_path = out_dir / f"ws_scope_quotes_{stamp}.csv"
    detail_fields = ["scope", "stk_cd", "cur_prc", "pred_pre", "flu_rt", "trde_qty", "trade_time", "exchange", "received_at"]
    with detail_csv_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=detail_fields)
        writer.writeheader()
        for item in results:
            for quote in item["quotes"].values():
                writer.writerow({"scope": item["scope"], **quote})
    print("\n=== BENCHMARK SUMMARY ===")
    for item in results:
        print(f"{item['scope']}: {item['received_count']}/{item['requested_count']} · first={item['first_quote_seconds']}s · elapsed={item['elapsed_seconds_after_registration']}s")
    print(f"JSON={json_path.relative_to(ROOT)}")
    print(f"CSV={csv_path.relative_to(ROOT)}")
    print(f"DETAIL_CSV={detail_csv_path.relative_to(ROOT)}")
    return 0 if all(x["login_ok"] and x["registration_ok"] for x in results) else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}")
        raise SystemExit(1)
