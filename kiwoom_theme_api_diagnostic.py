from pathlib import Path
import json
import time
import requests

BASE_DIR = Path(__file__).resolve().parent
APP_KEY_FILE = BASE_DIR / "30279526_appkey.txt"
SECRET_KEY_FILE = BASE_DIR / "30279526_secretkey.txt"
HOST = "https://api.kiwoom.com"
API_PATH = "/api/dostk/thme"
DELAY_SECONDS = 0.25
MAX_PAGES = 10

def read_key(path):
    return path.read_text(encoding="utf-8-sig").strip()

def get_token():
    r = requests.post(
        HOST + "/oauth2/token",
        headers={"Content-Type": "application/json;charset=UTF-8"},
        json={
            "grant_type": "client_credentials",
            "appkey": read_key(APP_KEY_FILE),
            "secretkey": read_key(SECRET_KEY_FILE),
        },
        timeout=20,
    )
    r.raise_for_status()
    data = r.json()
    token = data.get("token")
    if not token:
        raise RuntimeError(f"토큰 발급 실패: {data.get('return_msg', '응답에 token 없음')}")
    return token

def call_api(token, api_id, body):
    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "authorization": f"Bearer {token}",
        "api-id": api_id,
        "cont-yn": "N",
        "next-key": "",
    }
    r = requests.post(HOST + API_PATH, headers=headers, json=body, timeout=30)
    try:
        data = r.json()
    except ValueError:
        raise RuntimeError(f"{api_id}: JSON이 아닌 응답 (HTTP {r.status_code})")
    if r.status_code != 200:
        raise RuntimeError(f"{api_id}: HTTP {r.status_code}, {data.get('return_msg', '오류')}")
    if str(data.get("return_code", "0")) not in ("0",):
        raise RuntimeError(f"{api_id}: 키움 오류 {data.get('return_code')} - {data.get('return_msg')}")
    return data, r.headers

def fetch_pages(token, api_id, body, list_key):
    all_rows = []
    pages_meta = []
    cont_yn, next_key = "N", ""
    for page in range(MAX_PAGES):
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "authorization": f"Bearer {token}",
            "api-id": api_id,
            "cont-yn": cont_yn,
            "next-key": next_key,
        }
        r = requests.post(HOST + API_PATH, headers=headers, json=body, timeout=30)
        try:
            data = r.json()
        except ValueError:
            raise RuntimeError(f"{api_id}: JSON이 아닌 응답 (HTTP {r.status_code})")
        if r.status_code != 200 or str(data.get("return_code", "0")) != "0":
            raise RuntimeError(
                f"{api_id}: HTTP {r.status_code}, "
                f"{data.get('return_code')} - {data.get('return_msg')}"
            )
        rows = data.get(list_key, [])
        if isinstance(rows, list):
            all_rows.extend(rows)
        cont_yn = r.headers.get("cont-yn", "N")
        next_key = r.headers.get("next-key", "")
        pages_meta.append({
            "page": page + 1,
            "rows": len(rows) if isinstance(rows, list) else 0,
            "cont_yn": cont_yn,
            "has_next_key": bool(next_key),
        })
        if cont_yn != "Y" or not next_key:
            break
        if page + 1 < MAX_PAGES:
            time.sleep(DELAY_SECONDS)
    return all_rows, pages_meta

def main():
    print("키움 공식 테마 API 진단 시작 (조회 전용)")
    token = get_token()
    print("인증 성공")

    groups, group_pages = fetch_pages(
        token,
        "ka90001",
        {
            "qry_tp": "0",
            "stk_cd": "",
            "date_tp": "10",
            "thema_nm": "",
            "flu_pl_amt_tp": "1",
            "stex_tp": "1",
        },
        "thema_grp",
    )
    print(f"ka90001 테마그룹 수: {len(groups)}")
    print("첫 5개 그룹:", json.dumps(groups[:5], ensure_ascii=False, indent=2))

    detail = None
    detail_pages = []
    if groups:
        first = groups[0]
        group_code = str(first.get("thema_grp_cd", "")).strip()
        if group_code:
            detail_rows, detail_pages = fetch_pages(
                token,
                "ka90002",
                {
                    "date_tp": "2",
                    "thema_grp_cd": group_code,
                    "stex_tp": "1",
                },
                "thema_comp_stk",
            )
            detail = {
                "sample_group": first,
                "sample_group_code": group_code,
                "component_count": len(detail_rows),
                "first_10_components": detail_rows[:10],
            }
            print("ka90002 단일 테마 상세:", json.dumps(detail, ensure_ascii=False, indent=2))
        else:
            print("첫 번째 그룹에서 thema_grp_cd를 찾지 못해 상세 호출은 생략했습니다.")

    result = {
        "source": "Kiwoom REST API",
        "api_ids": ["ka90001", "ka90002"],
        "groups_count": len(groups),
        "groups_pages": group_pages,
        "groups": groups,
        "sample_detail": detail,
        "detail_pages": detail_pages,
        "note": "이 결과는 ka90001/ka90002 테마그룹 체계 진단용이며 ka10106 인포스탁 테마코드와 동일 체계인지 별도 대조가 필요합니다.",
    }
    path = BASE_DIR / "theme_api_diagnostic.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n진단 결과 저장: {path.name}")
    print("완료. API 키와 토큰은 결과 파일에 저장하지 않았습니다.")

if __name__ == "__main__":
    main()
