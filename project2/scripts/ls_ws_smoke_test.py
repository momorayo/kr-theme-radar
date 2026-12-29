from __future__ import annotations

"""Small, read-only LS stock WebSocket smoke test (one KOSPI + one KOSDAQ symbol)."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from ls_quote_client import LSQuoteClient  # noqa: E402


def _parse_symbols(value: str) -> list[str]:
    symbols = [item.strip().upper() for item in value.split(",") if item.strip()]
    for symbol in symbols:
        if len(symbol) != 6 or not symbol.isalnum():
            raise ValueError(f"종목코드는 영문/숫자 6자리여야 합니다: {symbol}")
    return list(dict.fromkeys(symbols))


def _safe_message(raw: str) -> tuple[dict, dict]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}, {"raw": raw[:300]}
    if not isinstance(payload, dict):
        return {}, {"value": str(payload)[:300]}
    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    body = payload.get("body") if isinstance(payload.get("body"), dict) else payload
    return header, body


def main() -> int:
    parser = argparse.ArgumentParser(description="LS 실시간 주식체결 WebSocket 연결 테스트")
    parser.add_argument("--kospi", default="", help="KOSPI 종목코드(쉼표 구분, 기본 1개 권장)")
    parser.add_argument("--kosdaq", default="", help="KOSDAQ 종목코드(쉼표 구분, 기본 1개 권장)")
    parser.add_argument("--wait", type=int, default=15, help="수신 대기 초(기본 15초)")
    args = parser.parse_args()

    kospi = _parse_symbols(args.kospi)
    kosdaq = _parse_symbols(args.kosdaq)
    subscriptions = [("S3_", code) for code in kospi] + [("K3_", code) for code in kosdaq]
    if not subscriptions:
        print("사용법: run_ls_ws_smoke_test.bat --kospi 005930 --kosdaq 247540")
        return 2
    if len(subscriptions) > 10:
        print("안전 테스트는 최대 10종목까지만 허용합니다. 우선 시장별 1~2종목으로 확인하세요.")
        return 2

    try:
        import websocket
    except ImportError:
        print("websocket-client가 설치되어 있지 않습니다. run_ls_ws_smoke_test.bat으로 실행하세요.")
        return 2

    ws_url = os.getenv("LS_WS_URL", "wss://openapi.ls-sec.co.kr:9443/websocket").strip()
    client = None
    ws = None
    received = 0
    tick_counts = {code: 0 for _, code in subscriptions}
    registered: list[tuple[str, str]] = []
    try:
        print("[AUTH] LS OAuth 토큰 발급 중 (키/시크릿은 출력하지 않습니다)")
        client = LSQuoteClient()
        token = client._token
        print("[WS] 연결 중:", ws_url)
        ws = websocket.create_connection(ws_url, timeout=2, enable_multithread=True)
        print("[WS] 연결 성공")

        for tr_cd, code in subscriptions:
            message = {
                "header": {"token": token, "tr_type": "3"},
                "body": {"tr_cd": tr_cd, "tr_key": code},
            }
            ws.send(json.dumps(message, separators=(",", ":")))
            registered.append((tr_cd, code))
            print(f"[SUB] 등록 요청 {tr_cd} {code}")
            time.sleep(0.05)

        deadline = time.monotonic() + max(3, min(args.wait, 60))
        while time.monotonic() < deadline:
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not raw:
                continue
            received += 1
            header, body = _safe_message(raw if isinstance(raw, str) else raw.decode("utf-8", "replace"))
            tr_cd = str(body.get("tr_cd") or header.get("tr_cd") or "")
            code = str(body.get("shcode") or body.get("ex_shcode") or "").strip().upper()
            if code in tick_counts and tr_cd in {"S3_", "K3_"}:
                tick_counts[code] += 1
                print(
                    f"[TICK] {tr_cd} {code} price={body.get('price')} "
                    f"drate={body.get('drate')} chetime={body.get('chetime')}"
                )
            elif received <= 8:
                # Print only protocol status fields; never print tokens or full headers.
                print(f"[RECV] tr_cd={tr_cd or '-'} body_keys={','.join(list(body)[:12])}")

        print("\n[RESULT]")
        print(f"WebSocket 수신 메시지: {received}")
        for code, count in tick_counts.items():
            print(f"{code}: 체결 틱 {count}건")
        if any(tick_counts.values()):
            print("판정: 실시간 체결 데이터 수신 성공")
        elif received:
            print("판정: 연결 및 메시지 수신은 성공, 체결 틱은 미확인 (장 운영시간에 재검증 권장)")
        else:
            print("판정: 연결은 성공했으나 수신 메시지 없음 (장 운영시간 및 구독 응답 확인 필요)")
        return 0
    except Exception as exc:
        print(f"[ERROR] {type(exc).__name__}: {str(exc)[:400]}")
        return 1
    finally:
        if ws is not None:
            for tr_cd, code in registered:
                try:
                    ws.send(json.dumps({
                        "header": {"token": client._token, "tr_type": "4"},
                        "body": {"tr_cd": tr_cd, "tr_key": code},
                    }, separators=(",", ":")))
                except Exception:
                    pass
            try:
                ws.close()
            except Exception:
                pass
        if client is not None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
