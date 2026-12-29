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

# File location: experiments/kiwoom_ws_quote_test/test_kiwoom_ws_quotes_all.py
ROOT = Path(__file__).resolve().parents[2]
REST_HOST = os.getenv("KIWOOM_API_HOST", "https://api.kiwoom.com").rstrip("/")
WS_URL = os.getenv("KIWOOM_WS_URL", "wss://api.kiwoom.com:10000/api/websocket")
DEFAULT_INPUT = ROOT / "benchmarks" / "krx_eod_20261221" / "universe_20261221.csv"
DEFAULT_WAIT_SECONDS = 20
MAX_ITEMS_PER_CONNECTION = 200


def read_credential(env_name: str, filename: str, legacy_filename: str | None = None) -> str:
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
    raise FileNotFoundError(f"{env_name} 환경변수 또는 프로젝트 루트의 {filename} 파일이 필요합니다.")


def get_token() -> str:
    appkey = read_credential("KIWOOM_APP_KEY", "kiwoom_appkey.txt", "30279526_appkey.txt")
    secret = read_credential("KIWOOM_APP_SECRET", "kiwoom_secretkey.txt", "30279526_secretkey.txt")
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


def load_codes(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(f"종목 목록 CSV를 찾을 수 없습니다: {path}")
    candidates = ("stk_cd", "symbol", "code", "종목코드", "단축코드")
    with path.open("r", newline="", encoding="utf-8-sig") as fp:
        reader = csv.DictReader(fp)
        if not reader.fieldnames:
            raise ValueError("CSV 헤더를 읽을 수 없습니다.")
        field = next((name for name in candidates if name in reader.fieldnames), None)
        if field is None:
            raise ValueError(f"종목코드 컬럼을 찾지 못했습니다. headers={reader.fieldnames}")
        result: list[str] = []
        seen: set[str] = set()
        for row in reader:
            raw = str(row.get(field) or "").strip()
            code = raw.zfill(6) if raw.isdigit() else raw.upper()
            if code and code not in seen:
                seen.add(code)
                result.append(code)
    if not result:
        raise ValueError("CSV에서 유효한 종목코드를 찾지 못했습니다.")
    return result


def parse_real_message(msg: dict[str, Any], requested: set[str], received: dict[str, dict[str, Any]]) -> int:
    if msg.get("trnm") != "REAL":
        return 0
    count = 0
    for item in msg.get("data", []):
        if item.get("type") != "0B":
            continue
        raw_code = str(item.get("item", "")).strip()
        code = raw_code.zfill(6) if raw_code.isdigit() else raw_code.upper()
        values = item.get("values") or {}
        if code in requested and values.get("10") not in (None, ""):
            received[code] = {
                "stk_cd": code,
                "cur_prc": values.get("10", ""),
                "pred_pre": values.get("11", ""),
                "flu_rt": values.get("12", ""),
                "trde_qty": values.get("13", ""),
                "trade_time": values.get("20", ""),
                "exchange": values.get("9081", ""),
                "received_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            }
            count += 1
    return count


async def run_batch(batch_no: int, codes: list[str], token: str, wait_seconds: int) -> dict[str, Any]:
    """Keep one WebSocket connection open for this batch; all batches run concurrently."""
    try:
        import websockets
    except ImportError as exc:
        raise RuntimeError("websockets 패키지가 없습니다. 기존 websocket 테스트 환경을 사용하세요.") from exc

    requested = set(codes)
    received: dict[str, dict[str, Any]] = {}
    login_ok = False
    registration_ok = False
    first_quote_seconds = None
    started = None
    raw_message_count = 0
    real_message_count = 0
    registration_message = None
    error = None

    try:
        print(f"[BATCH {batch_no:02d}] CONNECT items={len(codes)}", flush=True)
        async with websockets.connect(
            WS_URL, open_timeout=20, close_timeout=5, ping_interval=20, ping_timeout=20
        ) as ws:
            await ws.send(json.dumps({"trnm": "LOGIN", "token": token}, ensure_ascii=False))
            login_deadline = time.monotonic() + 30
            while time.monotonic() < login_deadline:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, login_deadline-time.monotonic()))
                msg = json.loads(raw)
                raw_message_count += 1
                trnm = msg.get("trnm")
                if trnm == "PING":
                    await ws.send(json.dumps(msg, ensure_ascii=False))
                    continue
                if trnm == "LOGIN":
                    rc = msg.get("return_code")
                    if str(rc) != "0":
                        raise RuntimeError(f"WebSocket 로그인 실패: {rc} / {msg.get('return_msg')}")
                    login_ok = True
                    await ws.send(json.dumps({
                        "trnm": "REG", "grp_no": "1", "refresh": "1",
                        "data": [{"item": codes, "type": ["0B"]}],
                    }, ensure_ascii=False))
                    print(f"[BATCH {batch_no:02d}] LOGIN_OK REG_SENT={len(codes)}", flush=True)
                    continue
                if trnm == "REG":
                    rc = msg.get("return_code")
                    if str(rc) != "0":
                        raise RuntimeError(f"실시간 등록 실패: {rc} / {msg.get('return_msg')}")
                    registration_ok = True
                    registration_message = msg
                    started = time.perf_counter()
                    break
            if not registration_ok:
                raise TimeoutError("로그인/실시간 등록 응답 제한시간 초과")

            deadline = time.monotonic() + wait_seconds
            while time.monotonic() < deadline:
                remaining = max(0.1, deadline - time.monotonic())
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=min(2.0, remaining))
                except asyncio.TimeoutError:
                    continue
                msg = json.loads(raw)
                raw_message_count += 1
                if msg.get("trnm") == "PING":
                    await ws.send(json.dumps(msg, ensure_ascii=False))
                    continue
                before = len(received)
                parsed = parse_real_message(msg, requested, received)
                if parsed:
                    real_message_count += 1
                if first_quote_seconds is None and len(received) > before:
                    first_quote_seconds = round(time.perf_counter() - started, 3)
                if len(received) == len(codes):
                    break
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        print(f"[BATCH {batch_no:02d}] ERROR {error}", flush=True)

    elapsed = round(time.perf_counter() - started, 3) if started is not None else None
    missing = [code for code in codes if code not in received]
    result = {
        "batch": batch_no,
        "requested_count": len(codes),
        "login_ok": login_ok,
        "registration_ok": registration_ok,
        "received_unique_count": len(received),
        "received_ratio_pct": round(len(received) / len(codes) * 100, 2) if codes else 0,
        "missing_codes": missing,
        "first_quote_seconds": first_quote_seconds,
        "elapsed_seconds_after_registration": elapsed,
        "wait_seconds": wait_seconds,
        "raw_message_count": raw_message_count,
        "real_message_count": real_message_count,
        "registration_response": registration_message,
        "error": error,
        "quotes": received,
    }
    print(
        f"[BATCH {batch_no:02d}] RESULT login={login_ok} reg={registration_ok} "
        f"received={len(received)}/{len(codes)} first={first_quote_seconds}s error={error}",
        flush=True,
    )
    return result


async def run_all(codes: list[str], token: str, wait_seconds: int) -> list[dict[str, Any]]:
    batches = [codes[i:i + MAX_ITEMS_PER_CONNECTION] for i in range(0, len(codes), MAX_ITEMS_PER_CONNECTION)]
    print(f"[CONCURRENT] opening {len(batches)} WebSocket connections", flush=True)
    # asyncio.gather starts all connection tasks together and keeps successful sockets alive
    # for the same observation window. Each task catches its own failure for full diagnostics.
    return await asyncio.gather(*[
        run_batch(index, batch, token, wait_seconds)
        for index, batch in enumerate(batches, start=1)
    ])


def main() -> int:
    parser = argparse.ArgumentParser(description="Kiwoom WebSocket 0B full-universe concurrent-connection test")
    parser.add_argument("--input-csv", default=str(DEFAULT_INPUT), help="전체 종목 목록 CSV")
    parser.add_argument("--wait", type=int, default=DEFAULT_WAIT_SECONDS, help="각 200종목 묶음의 수신 대기 초")
    parser.add_argument("--expected-count", type=int, default=2413, help="예상 고유 종목 수; 0이면 검증 생략")
    args = parser.parse_args()
    if not 1 <= args.wait <= 300:
        raise ValueError("--wait는 1~300 사이여야 합니다.")

    source = Path(args.input_csv).expanduser()
    if not source.is_absolute():
        source = ROOT / source
    codes = load_codes(source)
    if args.expected_count and len(codes) != args.expected_count:
        raise ValueError(f"종목 수 불일치: expected={args.expected_count}, actual={len(codes)}. 실행을 중단합니다.")

    batches = (len(codes) + MAX_ITEMS_PER_CONNECTION - 1) // MAX_ITEMS_PER_CONNECTION
    print("=== KIWOOM WEBSOCKET 0B FULL UNIVERSE TEST ===", flush=True)
    print("READ ONLY · 주문/매매 없음 · 연결당 최대 200종목 · 13개 연결 동시 유지", flush=True)
    print(f"[INPUT] {source} unique_codes={len(codes)} batches={batches} wait_per_batch={args.wait}s", flush=True)
    print("[NOTE] 전체 유니버스를 200개씩 나눠 최대 13개 WebSocket 연결을 동시에 유지합니다. 서버 연결 제한에 따라 일부 연결은 실패할 수 있습니다.", flush=True)

    token = get_token()
    print("[AUTH] REST access token issued", flush=True)
    results = asyncio.run(run_all(codes, token, args.wait))

    all_quotes: dict[str, dict[str, Any]] = {}
    batch_summary = []
    missing_all: list[str] = []
    for result in results:
        all_quotes.update(result.pop("quotes"))
        missing_all.extend(result["missing_codes"])
        batch_summary.append({k: v for k, v in result.items() if k != "registration_response"})

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = ROOT / "data" / "processed" / "websocket_test"
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "tested_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider": "Kiwoom WebSocket",
        "real_type": "0B",
        "source_csv": str(source),
        "requested_total": len(codes),
        "batch_size_limit": MAX_ITEMS_PER_CONNECTION,
        "batch_count": len(results),
        "received_unique_total": len(all_quotes),
        "missing_unique_total": len(set(missing_all)),
        "coverage_pct": round(len(all_quotes) / len(codes) * 100, 2),
        "simultaneous_full_universe": True,
        "test_method": "Concurrent independent WebSocket connections, up to 200 symbols per connection.",
        "connection_errors": sum(1 for item in batch_summary if item.get("error")),
        "batches": batch_summary,
        "missing_codes": sorted(set(missing_all)),
    }
    json_path = out_dir / f"ws_full_universe_{stamp}.json"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    detail_path = out_dir / f"ws_full_universe_quotes_{stamp}.csv"
    fields = ["stk_cd", "cur_prc", "pred_pre", "flu_rt", "trde_qty", "trade_time", "exchange", "received_at"]
    with detail_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for code in codes:
            if code in all_quotes:
                writer.writerow(all_quotes[code])

    missing_path = out_dir / f"ws_full_universe_missing_{stamp}.csv"
    with missing_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp)
        writer.writerow(["stk_cd"])
        writer.writerows([[code] for code in sorted(set(missing_all))])

    print(
        f"[TOTAL] requested={len(codes)} received_unique={len(all_quotes)} "
        f"missing={len(set(missing_all))} coverage={summary['coverage_pct']}% batches={len(results)}",
        flush=True,
    )
    print(f"[SAVED] {json_path}", flush=True)
    print(f"[SAVED] {detail_path}", flush=True)
    print(f"[SAVED] {missing_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
