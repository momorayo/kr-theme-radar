P2 SQLite 최적화 패치

적용 대상
- P2 성능 계측 2차 패치(PATCH2)를 적용한 현재 프로젝트
- 프로젝트 루트에 압축을 풀어 아래 경로대로 덮어쓰기

포함 파일
- project1/scripts/toss_client.py
- project1/scripts/toss_rate_limiter.py
- project2/tests/test_toss_client_detailed_metrics.py
- project2/tests/test_toss_sqlite_atomic_response.py

변경 내용
1. API 응답 후 수행하던 observe()와 log_event()의 SQLite 쓰기를
   record_response() 한 번으로 통합합니다.
2. 호출 제한 상태(rate_state) 갱신과 요청 이력(request_events) 기록을
   하나의 BEGIN IMMEDIATE 트랜잭션에서 함께 커밋합니다.
3. GET 요청과 OAuth 토큰 요청 모두 통합 기록 방식을 사용합니다.
4. 상세 성능 로그는 기존 두 구간 대신 record_response_seconds와
   sqlite_write_transactions=1을 기록합니다.
5. 기존 observe(), log_event() 메서드는 다른 코드와의 호환성을 위해 유지합니다.

변경하지 않는 항목
- API 호출 순서 및 직렬 실행
- 호출 제한기 acquire() 동작과 최소 간격
- 429 재시도 횟수, 대기시간, 쿨다운 정책
- 토큰 저장/갱신 로직
- 캐시, UI, BAT, P1/P3 기능
- SQLite 테이블 및 기존 컬럼 구조

적용 방법
1. 기존 프로젝트 폴더를 백업합니다.
2. 실행 중인 로컬 서버를 종료합니다.
3. 이 ZIP을 프로젝트 최상위 폴더에 압축 해제하고 파일을 덮어씁니다.
4. 기존 BAT로 서버를 실행합니다.
5. T10, T30, T50, ALL을 각각 실행합니다.
6. 새 성능 JSON 4개와 서버 로그를 공유해 주세요.

검증
- API 네트워크 호출 없이 수행하는 단위 테스트 4개 포함
- 테스트는 SQLite 임시 DB에서 성공/429 응답의 상태 갱신 및 이벤트 기록을 검증합니다.
- 실제 Toss API 호출과 사용자 PC에서의 성능 개선은 패치 적용 후 별도 확인이 필요합니다.

주의
- 이 패치는 DB의 두 쓰기 트랜잭션을 하나로 줄이는 변경입니다.
- 측정된 실행시간이 반드시 같은 비율로 줄어든다고 보장하지 않습니다.
- API 응답 처리와 상태 기록은 계속 동기식이며, 병렬 호출은 도입하지 않습니다.
