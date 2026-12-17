P3 Intelligence Core v0.3.1 — DART 원문 수집 안정화 패치

목표
- 신규 DART 공시 원문을 먼저 다운로드합니다.
- 이미 FETCHED인 공시는 반복 다운로드하지 않습니다.
- 실패한 공시는 FAILED 상태와 오류를 저장하고 다음 실행에서 재시도할 수 있습니다.
- 원문 수집 상태를 analysis.source_document 및 intelligence_event.source_document에 보존합니다.
- 원문 텍스트/ZIP/API 키는 DB에 저장하지 않습니다.
- 기존 분석 필드와 DB 스키마는 변경하지 않습니다.

설치
1. P3 서버를 종료합니다.
2. ZIP을 프로젝트 루트(F:\정리 폴더\개발\kr-theme-radar)에 압축 해제합니다.
3. 폴더 병합을 허용하고 아래 파일만 덮어씁니다.
   - project3\scripts\server.py
   - project3\scripts\storage.py
   - project3\scripts\p3_intelligence\integration.py
4. P3를 기존 run_project3.bat으로 실행합니다.
5. http://127.0.0.1:8767/api/health 에서 intelligence_core_version 0.3.1 확인
6. 가구 테마를 다시 수집한 뒤 /api/theme?code=250 에서 article.analysis.source_document 확인

상태
- FETCHED: OpenDART 원문 ZIP을 받아 텍스트를 추출함
- FAILED: 원문 요청/응답/추출 실패. error에 실패 정보 보존
- NOT_FETCHED: 아직 다운로드 시도하지 않음

주의
- 한 번의 수집 실행에서 최대 5건의 DART 원문만 시도합니다.
- 신규 미시도 공시를 먼저 처리하고, 실패 건은 그 다음 재시도합니다.
- 이미 FETCHED인 공시는 다시 요청하지 않습니다.
- 원문 요청은 사용자의 기존 DART_API_KEY를 사용합니다.
- 이 패치는 기존 DB 파일이나 .env를 포함하지 않습니다.
