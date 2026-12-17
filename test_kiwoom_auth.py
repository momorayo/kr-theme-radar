from pathlib import Path
import requests

BASE_DIR = Path(__file__).resolve().parent

APP_KEY_FILE = BASE_DIR / "30279526_appkey.txt"
SECRET_KEY_FILE = BASE_DIR / "30279526_secretkey.txt"


def read_key(file_path):
    if not file_path.exists():
        raise FileNotFoundError(f"키 파일을 찾을 수 없습니다: {file_path.name}")

    return file_path.read_text(encoding="utf-8-sig").strip()


def main():
    print("=== 키움 API 인증 테스트 ===")

    if not APP_KEY_FILE.exists() or not SECRET_KEY_FILE.exists():
        print("키 파일이 없습니다. 파일 위치와 이름을 확인해주세요.")
        return

    app_key = read_key(APP_KEY_FILE)
    secret_key = read_key(SECRET_KEY_FILE)

    print("\n접속 환경을 선택하세요.")
    print("1. 실전투자")
    print("2. 모의투자")

    choice = input("선택 (1 또는 2): ").strip()

    if choice == "1":
        host = "https://api.kiwoom.com"
    elif choice == "2":
        host = "https://mockapi.kiwoom.com"
    else:
        print("잘못된 선택입니다.")
        return

    url = host + "/oauth2/token"

    headers = {
        "Content-Type": "application/json;charset=UTF-8"
    }

    body = {
        "grant_type": "client_credentials",
        "appkey": app_key,
        "secretkey": secret_key
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json=body,
            timeout=20
        )

        result = response.json()

        if response.status_code == 200 and result.get("token"):
            print("\n인증 성공!")
            print("토큰 발급 완료")
            print("만료 시각:", result.get("expires_dt"))
            print("토큰 종류:", result.get("token_type"))
        else:
            print("\n인증 실패")
            print("HTTP 상태:", response.status_code)
            print("오류 코드:", result.get("return_code"))
            print("오류 내용:", result.get("return_msg"))

    except requests.exceptions.RequestException as e:
        print("\n통신 오류:", str(e))
    except ValueError:
        print("\n서버 응답을 읽을 수 없습니다.")


if __name__ == "__main__":
    main()