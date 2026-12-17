from __future__ import annotations
import csv, json, os, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import requests

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw" / "kiwoom_theme_group"
OUT_DIR = ROOT / "data" / "processed"
APP_KEY_FILE = ROOT / "30279526_appkey.txt"
SECRET_KEY_FILE = ROOT / "30279526_secretkey.txt"
HOST = "https://api.kiwoom.com"
API_PATH = "/api/dostk/thme"
REQUEST_DELAY = 0.30
MAX_RETRIES = 3
TIMEOUT = 30
GROUP_API_ID = "ka90001"
DETAIL_API_ID = "ka90002"
GROUP_BODY = {
    "qry_tp": "0", "stk_cd": "", "date_tp": "10",
    "thema_nm": "", "flu_pl_amt_tp": "1", "stex_tp": "1",
}

def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

def read_secret(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"프로젝트 루트에 인증 파일이 없습니다: {path.name}")
    value = path.read_text(encoding="utf-8-sig").strip()
    if not value:
        raise ValueError(f"인증 파일이 비어 있습니다: {path.name}")
    return value

def write_json_atomic(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)

def get_token(session):
    response = session.post(
        HOST + "/oauth2/token",
        headers={"Content-Type": "application/json;charset=UTF-8"},
        json={"grant_type":"client_credentials",
              "appkey":read_secret(APP_KEY_FILE),
              "secretkey":read_secret(SECRET_KEY_FILE)},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("token")
    if not token:
        raise RuntimeError(f"토큰 발급 실패: {payload.get('return_code')} / {payload.get('return_msg','token 없음')}")
    return token

def post_api(session, token, api_id, body, cont_yn="N", next_key=""):
    headers = {
        "Content-Type":"application/json;charset=UTF-8",
        "authorization":f"Bearer {token}",
        "api-id":api_id, "cont-yn":cont_yn, "next-key":next_key,
    }
    last_error = None
    for attempt in range(1, MAX_RETRIES+1):
        try:
            response = session.post(HOST+API_PATH, headers=headers, json=body, timeout=TIMEOUT)
            payload = response.json()
            if response.status_code != 200:
                raise RuntimeError(f"HTTP {response.status_code}: {payload.get('return_msg','응답 오류')}")
            if str(payload.get("return_code","0")) != "0":
                raise RuntimeError(f"Kiwoom {payload.get('return_code')}: {payload.get('return_msg','API 오류')}")
            return payload, response.headers.get("cont-yn","N"), response.headers.get("next-key","")
        except Exception as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(1.5*attempt)
    raise RuntimeError(f"{api_id} 호출 실패: {last_error}")

def fetch_pages(session, token, api_id, body, list_key):
    rows, page_log = [], []
    cont_yn, next_key = "N", ""
    for page in range(1,101):
        payload, next_cont, next_cursor = post_api(session, token, api_id, body, cont_yn, next_key)
        page_rows = payload.get(list_key, [])
        if not isinstance(page_rows, list):
            raise TypeError(f"{api_id}: {list_key} 응답이 배열이 아닙니다.")
        rows.extend(page_rows)
        page_log.append({"page":page,"row_count":len(page_rows),"cont_yn":next_cont,"has_next_key":bool(next_cursor)})
        if next_cont != "Y" or not next_cursor:
            break
        cont_yn, next_key = next_cont, next_cursor
        time.sleep(REQUEST_DELAY)
    else:
        raise RuntimeError(f"{api_id}: 100페이지 초과")
    return rows, page_log

def write_csv_atomic(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+".tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)

def collect(progress_callback=None):
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RAW_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    progress = {"run_id":run_id,"started_at":now_iso(),"completed_codes":{},"errors":[]}
    session = requests.Session()
    if progress_callback: progress_callback("키움 인증 중", 0, 0)
    token = get_token(session)

    if progress_callback: progress_callback("테마 그룹 조회 중", 0, 0)
    groups, group_pages = fetch_pages(session, token, GROUP_API_ID, GROUP_BODY, "thema_grp")
    if not groups:
        raise RuntimeError("테마 그룹이 0건입니다. 기존 데이터는 유지합니다.")
    codes = [str(x.get("thema_grp_cd","")).strip() for x in groups]
    if any(not x for x in codes) or len(codes) != len(set(codes)):
        raise RuntimeError("테마 그룹 코드 누락 또는 중복. 기존 데이터는 유지합니다.")

    write_json_atomic(run_dir/"ka90001_groups_raw.json", {
        "api_id":GROUP_API_ID,"collected_at":now_iso(),"request_body":GROUP_BODY,
        "page_log":group_pages,"count":len(groups),"rows":groups,
    })
    members, failed = [], []
    for i, group in enumerate(groups, 1):
        code = str(group["thema_grp_cd"]).strip()
        name = str(group.get("thema_nm",""))
        body = {"date_tp":"2","thema_grp_cd":code,"stex_tp":"1"}
        try:
            rows, pages = fetch_pages(session, token, DETAIL_API_ID, body, "thema_comp_stk")
            write_json_atomic(run_dir/f"detail_{code}.json", {
                "api_id":DETAIL_API_ID,"collected_at":now_iso(),"request_body":body,
                "group":group,"page_log":pages,"count":len(rows),"rows":rows,
            })
            for row in rows:
                members.append({"thema_grp_cd":code,"thema_nm":name,**row})
            progress["completed_codes"][code] = {"thema_nm":name,"member_count":len(rows),"pages":len(pages)}
        except Exception as exc:
            failed.append({"thema_grp_cd":code,"thema_nm":name,"error":str(exc)})
        progress["errors"] = failed
        progress["finished_groups"] = i
        write_json_atomic(OUT_DIR/"project1_collection_progress.json", progress)
        if progress_callback: progress_callback(f"테마 상세 수집 {i}/{len(groups)}", i, len(groups))
        time.sleep(REQUEST_DELAY)

    fields = ["thema_grp_cd","thema_nm","stk_cd","stk_nm","cur_prc","flu_sig","pred_pre","flu_rt",
              "acc_trde_qty","sel_bid","sel_req","buy_bid","buy_req","dt_prft_rt_n"]
    # Always archive the run, even if partial. Only promote a complete run to active data.
    write_csv_atomic(OUT_DIR/f"theme_group_members_{run_id}.csv", members, fields)
    progress.update({"finished_at":now_iso(),"group_count":len(groups),
                     "member_row_count":len(members),"failed_group_count":len(failed)})
    write_json_atomic(run_dir/"collection_summary.json", progress)
    write_json_atomic(OUT_DIR/"project1_collection_progress.json", progress)
    if failed or len(progress["completed_codes"]) != len(groups):
        raise RuntimeError(f"부분 수집: 성공 {len(progress['completed_codes'])}/{len(groups)}, 실패 {len(failed)}. 기존 활성 데이터는 유지했습니다.")
    if not members:
        raise RuntimeError("구성 종목이 0건입니다. 기존 활성 데이터는 유지했습니다.")
    # Atomic promotion: UI reads only this file, so failed runs never replace working data.
    write_csv_atomic(OUT_DIR/"theme_members_active.csv", members, fields)
    meta = {
        "source":"Kiwoom REST API","group_api":"ka90001","detail_api":"ka90002",
        "collected_at":now_iso(),"run_id":run_id,"theme_count":len(groups),
        "membership_rows":len(members),"unique_stocks":len({str(x.get("stk_cd","")).strip() for x in members}),
        "failed_groups":0,
    }
    write_json_atomic(OUT_DIR/"project1_active_metadata.json", meta)
    return meta
