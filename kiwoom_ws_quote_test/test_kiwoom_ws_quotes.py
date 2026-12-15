from __future__ import annotations
import asyncio, csv, json, sys, time
from datetime import datetime
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
KEY_FILE = ROOT / '30279526_appkey.txt'
SECRET_FILE = ROOT / '30279526_secretkey.txt'
QUOTE_DIR = ROOT / 'data' / 'processed' / 'project2_quotes'
REST_HOST = 'https://api.kiwoom.com'
WS_URL = 'wss://api.kiwoom.com:10000/api/websocket'
WAIT_SECONDS = 20


def read_secret(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f'{path.name} 파일이 프로젝트 루트에 없습니다.')
    value = path.read_text(encoding='utf-8-sig').strip()
    if not value:
        raise ValueError(f'{path.name} 파일이 비어 있습니다.')
    return value


def get_token() -> str:
    response = requests.post(
        REST_HOST + '/oauth2/token',
        headers={'Content-Type': 'application/json;charset=UTF-8'},
        json={
            'grant_type': 'client_credentials',
            'appkey': read_secret(KEY_FILE),
            'secretkey': read_secret(SECRET_FILE),
        }, timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    token = data.get('token')
    if not token:
        raise RuntimeError(f"토큰 발급 실패: {data.get('return_code')} / {data.get('return_msg')}")
    return token


def latest_codes() -> list[str]:
    files = sorted(QUOTE_DIR.glob('stock_quotes_*.csv'), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise FileNotFoundError('P2 시세 CSV가 없습니다. 먼저 T10을 실행해 종목 목록을 만들어 주세요.')
    with files[0].open('r', newline='', encoding='utf-8-sig') as fp:
        rows = list(csv.DictReader(fp))
    codes = []
    for row in rows:
        code = str(row.get('stk_cd', '')).strip().zfill(6)
        if code.strip('0') and code not in codes:
            codes.append(code)
    if not codes:
        raise ValueError(f'최근 시세 CSV에서 종목코드를 찾지 못했습니다: {files[0].name}')
    if len(codes) > 200:
        raise ValueError(f'종목 {len(codes)}개: 키움 실시간 시세 세션 한도 200개를 초과합니다.')
    print(f'[INPUT] source={files[0].name} unique_codes={len(codes)}')
    return codes


async def run_test(codes: list[str], token: str) -> dict:
    try:
        import websockets
    except ImportError as exc:
        raise RuntimeError('websockets 패키지가 없습니다. install_websocket_test.bat을 먼저 실행하세요.') from exc

    started = time.perf_counter()
    received: dict[str, dict] = {}
    login_ok = False
    reg_ok = False
    reg_sent_at = None
    deadline = time.monotonic() + WAIT_SECONDS
    print(f'[WS] connecting {WS_URL}')

    async with websockets.connect(WS_URL, open_timeout=15, close_timeout=5, ping_interval=20, ping_timeout=20) as ws:
        await ws.send(json.dumps({'trnm': 'LOGIN', 'token': token}, ensure_ascii=False))
        print('[WS] LOGIN sent')
        while time.monotonic() < deadline:
            remaining = max(0.2, deadline - time.monotonic())
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=min(2.0, remaining))
            except asyncio.TimeoutError:
                if login_ok and not reg_sent_at:
                    await ws.send(json.dumps({
                        'trnm': 'REG', 'grp_no': '1', 'refresh': '1',
                        'data': [{'item': codes, 'type': ['0B']}],
                    }, ensure_ascii=False))
                    reg_sent_at = time.perf_counter()
                    print(f'[WS] REG sent items={len(codes)} type=0B')
                continue

            msg = json.loads(raw)
            trnm = msg.get('trnm')
            if trnm == 'PING':
                await ws.send(json.dumps(msg, ensure_ascii=False))
                continue
            if trnm == 'LOGIN':
                code = msg.get('return_code')
                if str(code) != '0':
                    raise RuntimeError(f"WebSocket 로그인 실패: {code} / {msg.get('return_msg')}")
                login_ok = True
                print('[WS] LOGIN success')
                await ws.send(json.dumps({
                    'trnm': 'REG', 'grp_no': '1', 'refresh': '1',
                    'data': [{'item': codes, 'type': ['0B']}],
                }, ensure_ascii=False))
                reg_sent_at = time.perf_counter()
                print(f'[WS] REG sent items={len(codes)} type=0B')
                continue
            if trnm == 'REG':
                rc = msg.get('return_code')
                if str(rc) != '0':
                    raise RuntimeError(f"실시간 등록 실패: {rc} / {msg.get('return_msg')}")
                reg_ok = True
                print(f"[WS] REG accepted elapsed={time.perf_counter()-reg_sent_at:.3f}s")
                continue
            if trnm == 'REAL':
                for item in msg.get('data', []):
                    if item.get('type') != '0B':
                        continue
                    code = str(item.get('item', '')).strip().zfill(6)
                    values = item.get('values') or {}
                    if code in codes and values.get('10') not in (None, ''):
                        received[code] = {
                            'stk_cd': code,
                            'cur_prc': values.get('10', ''),
                            'pred_pre': values.get('11', ''),
                            'flu_rt': values.get('12', ''),
                            'trde_qty': values.get('13', ''),
                            'trade_time': values.get('20', ''),
                            'exchange': values.get('9081', ''),
                            'received_at': datetime.now().astimezone().isoformat(timespec='seconds'),
                        }
                print(f'[WS] REAL received_symbols={len(received)}/{len(codes)}')
                if len(received) == len(codes):
                    break

        elapsed = time.perf_counter() - started
        return {
            'requested_count': len(codes), 'login_ok': login_ok, 'registration_ok': reg_ok,
            'received_count': len(received), 'missing_codes': [c for c in codes if c not in received],
            'elapsed_seconds': round(elapsed, 3), 'wait_seconds': WAIT_SECONDS,
            'quotes': received,
        }


def main() -> int:
    print('=== KIWOOM WEBSOCKET 0B QUOTE TEST (READ ONLY) ===')
    print('주의: 실시간 시세 등록만 수행하며 주문/매매 기능은 없습니다.')
    codes = latest_codes()
    token = get_token()
    print('[AUTH] REST access token issued')
    result = asyncio.run(run_test(codes, token))

    out_dir = ROOT / 'data' / 'processed' / 'websocket_test'
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    json_path = out_dir / f'ws_quote_test_{stamp}.json'
    csv_path = out_dir / f'ws_quote_test_{stamp}.csv'
    result['tested_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    fields = ['stk_cd', 'cur_prc', 'pred_pre', 'flu_rt', 'trde_qty', 'trade_time', 'exchange', 'received_at']
    with csv_path.open('w', newline='', encoding='utf-8-sig') as fp:
        writer = csv.DictWriter(fp, fieldnames=fields)
        writer.writeheader()
        for row in result['quotes'].values():
            writer.writerow(row)

    print('\n=== RESULT ===')
    print(f"login_ok={result['login_ok']} registration_ok={result['registration_ok']}")
    print(f"received={result['received_count']}/{result['requested_count']}")
    print(f"elapsed={result['elapsed_seconds']}s wait_limit={WAIT_SECONDS}s")
    if result['missing_codes']:
        print('missing_codes=' + ','.join(result['missing_codes']))
    print(f'JSON={json_path.relative_to(ROOT)}')
    print(f'CSV={csv_path.relative_to(ROOT)}')
    print('주의: 장중 체결이 없거나 장 종료 후에는 일부 종목의 REAL 수신이 없을 수 있습니다.')
    return 0 if result['login_ok'] and result['registration_ok'] else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f'[ERROR] {type(exc).__name__}: {exc}')
        raise SystemExit(1)
