
from pathlib import Path
import requests
import json
import csv

BASE_DIR = Path(__file__).resolve().parent

APP_KEY_FILE = BASE_DIR / "30279526_appkey.txt"
SECRET_KEY_FILE = BASE_DIR / "30279526_secretkey.txt"

HOST = "https://api.kiwoom.com"


def read_key(path):
    return path.read_text(encoding="utf-8-sig").strip()


def get_token():
    response = requests.post(
        HOST + "/oauth2/token",
        headers={"Content-Type": "application/json;charset=UTF-8"},
        json={
            "grant_type": "client_credentials",
            "appkey": read_key(APP_KEY_FILE),
            "secretkey": read_key(SECRET_KEY_FILE)
        },
        timeout=20
    )
    response.raise_for_status()

    data = response.json()

    if not data.get("token"):
        raise RuntimeError(f"토큰 발급 실패: {data}")

    return data["token"]


def get_theme_list(token):
    response = requests.post(
        HOST + "/api/dostk/thme",
        headers={
            "Content-Type": "application/json;charset=UTF-8",
            "authorization": f"Bearer {token}",
            "api-id": "ka10106",
            "cont-yn": "N",
            "next-key": ""
        },
        json={},
        timeout=20
    )

    print("HTTP 상태:", response.status_code)

    try:
        data = response.json()
    except ValueError:
        raise RuntimeError("서버 응답이 JSON 형식이 아닙니다.")

    # 토큰이나 인증정보가 포함될 수 있으므로 응답 원문 전체를 공개하지 않음
    print("서버 응답 필드:", list(data.keys()))
    print("응답 내용:", json.dumps(data, ensure_ascii=False, indent=2)[:5000])

    if response.status_code != 200:
        raise RuntimeError("테마 조회 요청 실패")

    if data.get("return_code", 0) not in (0, "0"):
        raise RuntimeError("키움 API 오류: " + str(data.get("return_msg", "내용 없음")))

    return data


def main():
    print("키움 인포스탁 테마 조회 시작")

    token = get_token()
    print("실전 서버 인증 성공")

    data = get_theme_list(token)

    with open(BASE_DIR / "theme_response.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("\n응답 저장 완료: theme_response.json")
    print("다음 단계에서 실제 테마 목록 구조를 분석합니다.")


if __name__ == "__main__":
    main()
