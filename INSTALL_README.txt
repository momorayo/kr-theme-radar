P3 Intelligence Core v0.3.0 — DART 종목 식별 및 원문 근거 검증

설치: P3 서버를 종료하고 이 ZIP을 프로젝트 루트에 압축 해제한 뒤 기존 project3 폴더에 병합/덮어쓰기하세요.
수정 파일: project3/scripts/providers.py, project3/scripts/server.py, project3/scripts/p3_intelligence/integration.py 및 테스트 2개.

주요 변경:
- DART raw_json의 corp_name, stock_code, rcept_no를 구조화 이벤트에 연결. 종목코드는 6자리 문자열로 보존.
- OpenDART 공식 공시서류 원본파일 API(document.xml, API 2019003)로 원문 ZIP을 가져와 텍스트 추출.
- 원문 조회는 수집 실행당 이벤트 후보 최대 5건으로 제한.
- 원문 조회 실패 시 수집 전체를 중단하지 않고 상태를 UNVERIFIED/NOT_FETCHED로 구분. 원문이 실제 확보된 경우에만 원문 발췌를 근거로 감사.
- 원문 전체 텍스트와 ZIP은 DB에 저장하지 않음. 요약된 근거 문장만 이벤트 구조에 저장. API 키는 기존 .env의 DART_API_KEY 사용.

검증: 독립 테스트 환경에서 전체 24개 단위 테스트 통과, 수정 Python 파일 컴파일 통과. 테스트는 DART 원문 ZIP 응답을 모의(mock)해 검증했으며 사용자 PC의 실제 인증키/네트워크를 통한 OpenDART 호출은 아직 검증하지 않았습니다.

설치 후 확인: 가구 테마를 재수집한 뒤 /api/theme?code=250 에서 article_id 1234/1233의 analysis.intelligence_event.ticker가 009240인지 확인. source_document.status가 FETCHED이면 실제 원문 다운로드 성공, NOT_FETCHED/UNVERIFIED이면 원문 호출이 이뤄지지 않았거나 실패한 상태입니다. evidence_audit.verdict가 VERIFIED라고 자동 단정하지 않으며 원문 근거가 불충분하면 REVIEW로 남습니다.
