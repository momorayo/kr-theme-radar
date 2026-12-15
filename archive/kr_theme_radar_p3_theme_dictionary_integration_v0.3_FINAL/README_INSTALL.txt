KR Theme Radar P3 — Theme Dictionary Integration v0.3

적용 대상: 기존 P3 v0.2 + NAVER API HUB 업데이트 기준
포함: project3/scripts/server.py, analyzer.py, providers.py, tests/test_core.py, theme_dictionary.py, data/project3/theme_keyword_dictionary.json
제외: .env, 인증키, catalyst.db, DART cache, P1/P2 데이터, 원시 수집자료

중요한 운영 상태
- 키워드 사전은 142개 테마 후보입니다. operational_status=NOT_FOR_PRODUCTION 및 기업별 UNVERIFIED 상태를 유지합니다.
- 키워드는 검색 쿼리 후보일 뿐, 기사 관련성/기업 사업 연관성/주가 인과관계를 증명하지 않습니다.
- API 호출 수는 기존 NAVER HUB 업데이트의 구조(테마 1회 + 구성종목별 1회)를 유지합니다. 각 회사 검색어에 대표 테마 키워드를 추가합니다.
- DART는 기존대로 상위 8개 구성종목만 조회합니다.
- 서버 health 응답에 사전 로딩 여부/개수/후보 상태를 표시합니다.

설치 전 반드시 P3 폴더 백업 후 서버를 종료하세요. ZIP을 프로젝트 루트에 풀어 경로를 덮어쓰면 됩니다. DB와 .env는 패키지에 없으므로 보존됩니다.

검증: Python 구문 검사 및 P3 단위 테스트 결과는 별도 검증 보고서 참고. 실제 NAVER API HUB 실계정 호출은 이 환경에서 수행하지 않았습니다.
