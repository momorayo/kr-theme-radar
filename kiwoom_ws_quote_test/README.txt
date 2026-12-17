KIWOOM WEBSOCKET 0B 범위별 성능 테스트
=====================================

목적
- P2-T가 생성한 최신 토스 시세 CSV의 종목코드를 입력으로 사용합니다.
- 키움 WebSocket 0B 주식체결 스트림의 등록 성공과 실제 체결 수신량을 분리해 측정합니다.
- T10/T30/T50/T100을 각각 독립 연결로 테스트합니다.
- 주문/매매 요청은 하지 않습니다.

사전 준비
1) 프로젝트 루트에서 kiwoom_ws_quote_test/install_websocket_test.bat 실행.
2) 키움 인증정보를 다음 중 한 방식으로 준비합니다.
   - Windows 환경변수 KIWOOM_APP_KEY, KIWOOM_APP_SECRET
   - 프로젝트 루트의 kiwoom_appkey.txt, kiwoom_secretkey.txt
   - 기존 파일명 30279526_appkey.txt, 30279526_secretkey.txt도 호환 지원
3) P2에서 T100 또는 전체 분석을 실행해 충분한 구성 종목 시세 CSV를 생성합니다.
4) 국내 장중에 kiwoom_ws_quote_test/run_websocket_test.bat 실행합니다.

기본 테스트
- 범위: 10, 30, 50, 100개
- 각 범위별 독립 WebSocket 연결
- 각 연결은 로그인 성공 후 REG 승인 시점부터 최대 20초 수신 대기
- 결과: data/processed/websocket_test 아래 JSON/CSV

직접 실행 예시 (프로젝트 루트)
  .venv\Scripts\python.exe kiwoom_ws_quote_test\test_kiwoom_ws_quotes.py --scopes 10,30,50,100 --wait 20
  .venv\Scripts\python.exe kiwoom_ws_quote_test\test_kiwoom_ws_quotes.py --scopes 10,30 --wait 60
  .venv\Scripts\python.exe kiwoom_ws_quote_test\test_kiwoom_ws_quotes.py --input-csv data\processed\toss_quotes\stock_quotes_YYYYMMDD_HHMMSS.csv

입력 CSV
- 우선순위: data/processed/toss_quotes/ 최신 CSV
- 호환 fallback: data/processed/project2_quotes/ 최신 CSV
- 최대 200개 고유 종목코드까지 지원

결과 해석
- login_ok: WebSocket 로그인 성공 여부
- registration_ok: 실시간 등록 승인 여부
- received_count: 지정 대기시간 안에 실제 0B 데이터를 받은 고유 종목 수
- received_ratio_pct: 요청 대비 수신 비율
- first_quote_seconds: 등록 승인 후 첫 실시간 데이터까지 걸린 시간
- elapsed_seconds_after_registration: 등록 승인 후 전체 대기/수신 시간

주의
- 등록 승인과 체결 데이터 수신은 별개입니다.
- 0B는 체결 이벤트 스트림이므로 거래가 없거나 장 종료 후인 종목은 수신되지 않을 수 있습니다.
- 동일한 종목 순서와 동일한 대기시간으로 비교하되, 서로 다른 시간대의 결과는 시장 체결 빈도 차이의 영향을 받습니다.
- 실제 장중 실측은 사용자 PC의 키움 인증 및 네트워크 환경에서 실행해야 합니다.

공식 가이드
https://openapi.kiwoom.com/guide/apiGuideContents/14/0B
https://openapi.kiwoom.com/m/guide/index?guideNum=06
