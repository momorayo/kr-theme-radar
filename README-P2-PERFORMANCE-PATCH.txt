KR THEME RADAR - P2 PERFORMANCE DIAGNOSTICS PATCH
=================================================

이 패치는 전체 프로젝트가 아니라 P2 성능 세부 계측에 필요한 파일만 포함합니다.

포함 파일
---------
1) project1/scripts/toss_client.py
   - 토스 API 요청별 HTTP 소요 시간, RateLimiter 대기, 재시도 횟수 계측

2) project2/scripts/theme_scope_collector.py
   - 랭킹 요청, 구성 종목 조회, 캐시 읽기/쓰기, 데이터 정규화 시간 계측
   - data/processed/performance/ 아래 실행별 JSON 기록 생성

3) project2/tests/test_toss_request_metrics.py
   - 요청 계측 기능 테스트

적용 방법
---------
1. 현재 사용 중인 kr-theme-radar 폴더를 먼저 복사해 백업합니다.
2. 이 ZIP을 현재 프로젝트 최상위 폴더에 압축 해제합니다.
   - 폴더 구조를 유지하고 기존 파일을 덮어써야 합니다.
   - 예: kr-theme-radar/project1/scripts/toss_client.py
3. run_project2.bat으로 서버를 실행합니다.
4. T10, T30, T50, ALL을 실행합니다.
5. 생성된 data/processed/performance 폴더를 확인합니다.

주의
----
- .env, API 키, 토스 인증정보는 포함하지 않았습니다.
- 기존 BAT, 서버, 웹 UI, P1/P3, 원본 데이터, 캐시 DB는 변경하지 않습니다.
- 이 패치는 성능 측정용이며 병렬 호출이나 호출 제한 정책 변경은 하지 않습니다.
- 적용 전 프로젝트 폴더를 백업하세요.
