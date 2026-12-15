KIWOOM WEBSOCKET 0B 독립 테스트
================================

목적
- 기존 P2 코드를 수정하지 않고 키움 WebSocket 0B 주식체결 시세 등록/수신을 검증합니다.
- 주문/매매 요청은 하지 않습니다.

준비
1) 이 폴더를 기존 kr-theme-radar 프로젝트 루트에 압축 해제합니다.
   예: kr-theme-radar/kiwoom_ws_quote_test/
2) 프로젝트 루트에 기존 인증 파일이 있어야 합니다.
   - 30279526_appkey.txt
   - 30279526_secretkey.txt
3) 기존 P2를 한 번 실행해 최신 종목 시세 CSV를 생성합니다.
4) install_websocket_test.bat 실행 (최초 1회)
5) 국내 장중에 run_websocket_test.bat 실행 권장

테스트 내용
- 최근 P2 시세 CSV에서 종목코드를 읽습니다.
- 기존 프로젝트와 같은 방식으로 REST access token을 발급합니다.
- WebSocket 로그인 후 0B 실시간 시세를 최대 200종목 한 번에 등록합니다.
- 최대 20초 동안 수신된 종목 수와 현재가/등락률을 기록합니다.
- 결과는 data/processed/websocket_test 아래 JSON/CSV로 저장합니다.

중요한 해석 주의
- 키움 공식 가이드의 0B는 실시간 체결 발생 시 데이터가 전달되는 스트림입니다.
- 따라서 등록 성공과 47개 종목의 현재가 47개 모두 즉시 수신은 다른 문제입니다.
- 장 종료 후 또는 거래가 없는 종목은 REAL 데이터가 안 올 수 있습니다.
- 미수신 종목이 있다고 해서 등록 실패로 단정하지 않습니다.
- 테스트는 기존 P2 분석 코드, CSV, 인증 파일을 수정하지 않습니다.

공식 문서
https://openapi.kiwoom.com/guide/apiGuideContents/14/0B
https://openapi.kiwoom.com/m/guide/index?guideNum=06
