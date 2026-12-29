P2 .env 자동 로드 패치

적용 파일
- project2/scripts/ls_quote_client.py
- project2/tests/test_ls_quote_client.py

변경 내용
- P2 시작 시 저장소 루트의 .env를 자동으로 읽습니다.
- 저장소 루트에 .env가 없으면 project2/.env를 확인합니다.
- 이미 Windows 환경변수로 설정된 값은 .env 값으로 덮어쓰지 않습니다.
- LS_APP_KEY, LS_APP_SECRET, LS_API_HOST 등 KEY=VALUE 형식을 지원합니다.
- 키와 시크릿 값은 로그에 출력하지 않습니다.
- 별도 python-dotenv 설치 없이 동작합니다.

적용 방법
1. ZIP 안의 project2 폴더를 기존 프로젝트에 덮어씁니다.
2. 기존 .env 파일은 그대로 둡니다. ZIP에는 .env가 포함되어 있지 않습니다.
3. P2 서버를 완전히 종료한 뒤 다시 실행합니다.

주의
- .env는 GitHub에 커밋하지 마세요.
- .env는 저장소 루트(kr-theme-radar/.env)에 두는 것을 권장합니다.
