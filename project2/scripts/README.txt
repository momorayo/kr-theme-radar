적용 방법
1. 이 ZIP을 임의 폴더에 압축 해제합니다.
2. 안의 ls_quote_client.py 파일 하나를 복사합니다.
3. 프로젝트 루트의 project2\scripts\ls_quote_client.py에 덮어씁니다.
   예: F:\정리 폴더\개발\kr-theme-radar\project2\scripts\ls_quote_client.py
4. P2 서버를 완전히 종료한 뒤 run_project2.bat으로 재실행합니다.

이 파일은 프로젝트 루트의 .env를 자동으로 읽으며 기존 OS 환경변수는 덮어쓰지 않습니다.
키/시크릿 값은 출력하거나 로그에 기록하지 않습니다.
