"""
Kiwoom Theme Group Collector
- Read-only collection using verified ka90001 / ka90002 request schemas.
- Collects all theme groups, then each group's constituent stocks.
- Saves immutable raw responses and resumable progress.
- Python 3.12 compatible; requires requests.
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent
RAW_DIR = BASE_DIR / "data" / "raw" / "kiwoom_theme_group"
OUT_DIR = BASE_DIR / "data" / "processed"
APP_KEY_FILE = BASE_DIR / "30279526_appkey.txt"
SECRET_KEY_FILE = BASE_DIR / "30279526_secretkey.txt"

HOST = "https://api.kiwoom.com"
API_PATH = "/api/dostk/thme"
REQUEST_DELAY = 0.30
MAX_RETRIES = 3
TIMEOUT = 30

GROUP_API_ID = "ka90001"
DETAIL_API_ID = "ka90002"

GROUP_BODY = {
    "qry_tp": "0",
    "stk_cd": "",
    "date_tp": "10",
    "thema_nm": "",
    "flu_pl_amt_tp": "1",
    "stex_tp": "1",
}

def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

def read_secret(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"인증 파일이 없습니다: {path.name}")
    value = path.read_text(encoding="utf-8-sig").strip()
    if not value:
        raise ValueError(f"인증 파일이 비어 있습니다: {path.name}")
    return value

def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)

def get_token(session: requests.Session) -> str:
    response = session.post(
        HOST + "/oauth2/token",
        headers={"Content-Type": "application/json;charset=UTF-8"},
        json={
            "grant_type": "client_credentials",
            "appkey": read_secret(APP_KEY_FILE),
            "secretkey": read_secret(SECRET_KEY_FILE),
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("token")
    if not token:
        raise RuntimeError(
            f"토큰 발급 실패: {payload.get('return_code')} / "
            f"{payload.get('return_msg', 'token 필드 없음')}"
        )
    return token

def post_kiwoom(
    session: requests.Session,
    token: str,
    api_id: str,
    body: dict[str, Any],
    cont_yn: str = "N",
    next_key: str = "",
) -> tuple[dict[str, Any], str, str]:
    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "authorization": f"Bearer {token}",
        "api-id": api_id,
        "cont-yn": cont_yn,
        "next-key": next_key,
    }

    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = session.post(
                HOST + API_PATH,
                headers=headers,
                json=body,
                timeout=TIMEOUT,
            )
            payload = response.json()
            if response.status_code != 200:
                raise RuntimeError(
                    f"HTTP {response.status_code}: "
                    f"{payload.get('return_msg', '응답 오류')}"
                )
            if str(payload.get("return_code", "0")) != "0":
                raise RuntimeError(
                    f"Kiwoom {payload.get('return_code')}: "
                    f"{payload.get('return_msg', 'API 오류')}"
                )
            return payload, response.headers.get("cont-yn", "N"), response.headers.get("next-key", "")
        except Exception as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(1.5 * attempt)
    raise RuntimeError(f"{api_id} 호출 실패 ({MAX_RETRIES}회): {last_error}")

def fetch_all_pages(
    session: requests.Session,
    token: str,
    api_id: str,
    body: dict[str, Any],
    list_key: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    page_log: list[dict[str, Any]] = []
    cont_yn, next_key = "N", ""

    for page_no in range(1, 101):
        payload, next_cont, next_cursor = post_kiwoom(
            session, token, api_id, body, cont_yn, next_key
        )
        page_rows = payload.get(list_key, [])
        if not isinstance(page_rows, list):
            raise TypeError(f"{api_id}: 응답의 {list_key}가 배열이 아닙니다.")
        rows.extend(page_rows)
        page_log.append({
            "page": page_no,
            "row_count": len(page_rows),
            "cont_yn": next_cont,
            "has_next_key": bool(next_cursor),
        })
        if next_cont != "Y" or not next_cursor:
            break
        cont_yn, next_key = next_cont, next_cursor
        time.sleep(REQUEST_DELAY)
    else:
        raise RuntimeError(f"{api_id}: 100페이지 초과. 무한조회 방지를 위해 중단했습니다.")

    return rows, page_log

def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

def main() -> int:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RAW_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    progress_path = OUT_DIR / "theme_group_collection_progress.json"
    progress = {"run_id": run_id, "started_at": now_iso(), "completed_codes": {}, "errors": []}
    session = requests.Session()

    print("[1/3] 키움 인증 중...")
    token = get_token(session)
    print("인증 성공 (토큰은 출력하거나 저장하지 않음)")

    print("[2/3] ka90001 테마그룹 전체 조회...")
    groups, group_pages = fetch_all_pages(
        session, token, GROUP_API_ID, GROUP_BODY, "thema_grp"
    )
    if not groups:
        raise RuntimeError("테마그룹이 0건입니다. 수집을 중단합니다.")

    group_codes = [str(row.get("thema_grp_cd", "")).strip() for row in groups]
    if any(not code for code in group_codes):
        raise RuntimeError("테마그룹 코드가 비어 있는 항목이 있습니다.")
    if len(group_codes) != len(set(group_codes)):
        raise RuntimeError("테마그룹 코드 중복이 발견됐습니다.")

    write_json_atomic(run_dir / "ka90001_groups_raw.json", {
        "api_id": GROUP_API_ID,
        "collected_at": now_iso(),
        "request_body": GROUP_BODY,
        "page_log": group_pages,
        "count": len(groups),
        "rows": groups,
    })
    print(f"테마그룹 {len(groups)}개 확보 / 페이지 {len(group_pages)}개")

    print("[3/3] ka90002 테마별 구성종목 수집...")
    all_members: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []

    for index, group in enumerate(groups, start=1):
        code = str(group["thema_grp_cd"]).strip()
        name = str(group.get("thema_nm", ""))
        body = {
            "date_tp": "2",
            "thema_grp_cd": code,
            "stex_tp": "1",
        }
        try:
            members, pages = fetch_all_pages(
                session, token, DETAIL_API_ID, body, "thema_comp_stk"
            )
            raw = {
                "api_id": DETAIL_API_ID,
                "collected_at": now_iso(),
                "request_body": body,
                "group": group,
                "page_log": pages,
                "count": len(members),
                "rows": members,
            }
            write_json_atomic(run_dir / f"detail_{code}.json", raw)

            for member in members:
                all_members.append({
                    "thema_grp_cd": code,
                    "thema_nm": name,
                    **member,
                })

            progress["completed_codes"][code] = {
                "thema_nm": name,
                "member_count": len(members),
                "pages": len(pages),
                "completed_at": now_iso(),
            }
        except Exception as exc:
            failed.append({"thema_grp_cd": code, "thema_nm": name, "error": str(exc)})
            progress["errors"] = failed
        write_json_atomic(progress_path, progress)

        if index % 10 == 0 or index == len(groups):
            print(f"진행 {index}/{len(groups)} | 구성종목 누적 {len(all_members)} | 실패 {len(failed)}")
        time.sleep(REQUEST_DELAY)

    member_fields = [
        "thema_grp_cd", "thema_nm", "stk_cd", "stk_nm", "cur_prc",
        "flu_sig", "pred_pre", "flu_rt", "acc_trde_qty",
        "sel_bid", "sel_req", "buy_bid", "buy_req", "dt_prft_rt_n",
    ]
    write_csv(OUT_DIR / f"theme_group_members_{run_id}.csv", all_members, member_fields)
    write_json_atomic(OUT_DIR / f"theme_group_members_{run_id}.json", {
        "source": "Kiwoom REST API",
        "api_id": DETAIL_API_ID,
        "collected_at": now_iso(),
        "group_count": len(groups),
        "successful_group_count": len(progress["completed_codes"]),
        "failed_group_count": len(failed),
        "member_row_count": len(all_members),
        "members": all_members,
        "errors": failed,
    })

    progress["finished_at"] = now_iso()
    progress["group_count"] = len(groups)
    progress["member_row_count"] = len(all_members)
    progress["failed_group_count"] = len(failed)
    write_json_atomic(progress_path, progress)

    print("\n수집 종료")
    print(f"테마그룹: {len(groups)}")
    print(f"정상 상세조회: {len(progress['completed_codes'])}")
    print(f"실패: {len(failed)}")
    print(f"구성종목 매핑 행: {len(all_members)}")
    print(f"원본 보관: {run_dir}")
    print(f"CSV: {OUT_DIR / f'theme_group_members_{run_id}.csv'}")
    print(f"진행/오류 로그: {progress_path}")
    return 0 if not failed else 2

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n사용자 중단. 저장된 원본 및 진행 로그는 유지됩니다.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"\n오류: {exc}")
        raise SystemExit(1)
