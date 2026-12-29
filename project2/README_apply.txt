KR Theme Radar P2 - LS .env auto-load fix

적용 방법:
1. ZIP을 프로젝트 루트(F:\정리 폴더\개발\kr-theme-radar)에 압축 해제합니다.
2. project2\scripts\ls_quote_client.py 파일을 덮어씁니다.
3. P2 실행 창을 완전히 종료한 뒤 run_project2.bat로 다시 실행합니다.

project root의 .env에서 KEY=VALUE 형식의 값을 읽습니다.
이미 Windows 프로세스 환경변수에 설정된 값은 .env보다 우선합니다.
따라서 API 키/시크릿을 BAT 파일에 직접 넣을 필요가 없습니다.
테스트 파일은 검증용이며 적용 필수 파일은 아닙니다.
