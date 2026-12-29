KIWOOM WEBSOCKET 0B NXT 범위별 성능 테스트
=====================================

목적
- P2-T가 생성한 최신 토스 시세 CSV의 종목코드를 입력으로 사용합니다.
- 키움 WebSocket 0B 주식체결 스트림의 등록 성공과 실제 체결 수신량을 분리해 측정합니다.
- 기본적으로 T10/T30/T50/T100/T120을 각각 독립 연결로 테스트합니다.
- 입력 CSV가 120개보다 적으면 가능한 범위는 유지하고, 가장 큰 범위를 CSV의 실제 종목 수로 자동 조정합니다. 예: 117개면 T120 대신 T117.
- 주문/매매 요청은 하지 않습니다.

사전 준비
1) 프로젝트 루트에서 kiwoom_ws_quote_test/install_websocket_test.bat 실행.
2) 키움 인증정보를 다음 중 한 방식으로 준비합니다.
   - Windows 환경변수 KIWOOM_APP_KEY, KIWOOM_APP_SECRET
   - 프로젝트 루트의 kiwoom_appkey.txt, kiwoom_secretkey.txt
   - 기존 파일명 30279526_appkey.txt, 30279526_secretkey.txt도 호환 지원
3) P2에서 분석을 실행해 구성 종목 시세 CSV를 생성합니다. CSV의 실제 종목 수에 맞춰 테스트 범위가 자동 조정됩니다.
4) 국내 장중에 kiwoom_ws_quote_test/run_websocket_test.bat 실행합니다.

기본 테스트
- 기본 범위: 10, 30, 50, 100, 120개 (CSV 종목 수에 따라 마지막 범위 자동 조정)
- 각 범위별 독립 WebSocket 연결
- 각 연결은 로그인 성공 후 REG 승인 시점부터 최대 20초 수신 대기
- NXT 등록 종목코드는 원본 6자리 코드 뒤에 _NX를 붙여 전송
- 결과: data/processed/websocket_test 아래 JSON/CSV

직접 실행 예시 (프로젝트 루트)
  .venv\Scripts\python.exe kiwoom_ws_quote_test\test_kiwoom_ws_quotes.py --exchange NXT --scopes 10,30,50,100,120 --wait 20
  .venv\Scripts\python.exe kiwoom_ws_quote_test\test_kiwoom_ws_quotes.py --exchange KRX --scopes 10,30,50,100,120 --wait 20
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
- 동일한 종목 순서와 동일한 대기시간으로 비교하되, 서로 다른 시간대의 결과는 시장 체결 빈도 차이의 영향을 받습니다.
- 실제 장중 실측은 사용자 PC의 키움 인증 및 네트워크 환경에서 실행해야 합니다.

공식 가이드
https://openapi.kiwoom.com/guide/apiGuideContents/14/0B
https://openapi.kiwoom.com/m/guide/index?guideNum=06

NXT 등록 방식
- --exchange NXT 선택 시 각 종목코드를 6자리코드_NX로 변환해 REG 요청에 전달합니다.
- 응답 종목코드의 _NX 접미사는 제거해 원본 종목코드와 매칭합니다.
- 기본값은 KRX이므로 기존 직접 실행 명령의 동작은 유지됩니다.
