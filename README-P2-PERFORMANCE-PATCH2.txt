P2 상세 성능 계측 2차 패치

대상 프로젝트 루트에 압축을 풀어 기존 파일을 덮어쓰세요.
포함 파일:
- project1/scripts/toss_client.py
- project2/scripts/theme_scope_collector.py
- project2/tests/test_toss_client_detailed_metrics.py

변경 내용:
1) Toss API 요청을 limiter 호출, 토큰 조회, 실제 HTTP, 응답 JSON 처리,
   rate-limit 상태 반영, SQLite 요청 이벤트 기록 구간으로 나누어 계측합니다.
2) OAuth 토큰 조회/갱신도 인스턴스 캐시, 공유 SQLite 토큰, OAuth 재발급으로 구분해 기록합니다.
3) P2 구성 종목 조회 시 요청별 상세 계측을 기존 performance JSON에 저장합니다.
4) 성능 파일명에 마이크로초를 추가해 같은 초에 실행한 파일이 덮어써지지 않게 했습니다.

저장 위치:
data/processed/performance/p2_theme_scope_<run_id>.json

안전성:
- API 호출 순서, 직렬 처리, 재시도 횟수, rate limiter 정책은 변경하지 않습니다.
- UI, BAT, P1 데이터, P3, 캐시 TTL은 변경하지 않습니다.
- API 키, 시크릿, 액세스 토큰, 응답 본문은 성능 JSON에 기록하지 않습니다.
- 네트워크 API 호출 없이 동작하는 단위 테스트를 포함합니다.

적용 후:
1) 기존 서버를 종료합니다.
2) 이 패치를 프로젝트 루트에 덮어씁니다.
3) BAT로 서버를 다시 실행합니다.
4) T10, T30, T50, ALL을 각각 1회 실행합니다.
5) 새로 생성된 p2_theme_scope_*.json 파일을 업로드해 주세요.

참고: 이 패치는 계측 전용입니다. 성능 최적화(병렬 호출, 세션 구조 변경,
호출 간격 변경)는 상세 계측 결과를 확인한 뒤 별도 판단합니다.
