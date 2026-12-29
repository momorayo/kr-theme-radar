P3 복구 패키지 안내

이 패키지는 사용자가 업로드한 원본 project3(1).zip을 기준으로,
P3 Intelligence Core v0.2.0 패치 파일을 병합한 복구용 project3 폴더입니다.

복구 대상:
- project3/scripts/server.py
- project3/scripts/providers.py
- project3/scripts/analyzer.py
- project3/scripts/storage.py
- project3/scripts/theme_dictionary.py
- project3/scripts/p3_intelligence/*
- project3/web/index.html
- project3/requirements.txt
- 테스트 및 README

중요:
1. 먼저 현재 F:\정리 폴더\개발\kr-theme-radar\project3 폴더를
   project3_before_recovery 같은 이름으로 바꾸어 백업하세요.
2. 이 ZIP의 project3 폴더를
   F:\정리 폴더\개발\kr-theme-radar\ 아래에 압축 해제하세요.
3. 상위 폴더의 .env, API 키 파일, data 폴더, DB는 이 패키지에 포함되지 않으며
   삭제하거나 교체하지 마세요.
4. 기존 실행 파일 run_project3.bat은 상위 프로젝트 루트에 있는 파일을 그대로 사용하세요.
5. 복구 후 project3\requirements.txt가 존재하는지 먼저 확인하세요.

주의:
- 원본 업로드 ZIP에는 tests가 참조하는 외부 데이터 파일
  data/project3/theme_keyword_dictionary.json이 포함되지 않았습니다.
  이 파일은 별도 데이터 경로에 보존되어 있어야 합니다.
- 실제 사용자 PC에서의 서버 실행 및 DB 연결 검증은 아직 수행하지 않았습니다.
