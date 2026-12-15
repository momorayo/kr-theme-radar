# Project 02 — 독립 시세 수집 및 테마 성과 분석 엔진

## 역할
- P1은 테마·구성 종목 코드의 기준정보(테마 사전)로만 사용합니다.
- P2는 P1 CSV의 현재가/등락률 필드를 사용하지 않습니다.
- P2가 키움 REST API `ka10001`(주식기본정보요청)을 종목별로 직접 호출해 현재가(`cur_prc`), 등락률(`flu_rt`), 거래량(`trde_qty`)을 수집하고 테마 성과를 계산합니다.

## 실행
1. 프로젝트 루트에 기존 인증 파일 `30279526_appkey.txt`, `30279526_secretkey.txt`를 둡니다. 키 파일은 ZIP에 포함하지 않습니다.
2. `run_project2.bat` 실행 후 `http://127.0.0.1:8766` 접속.
3. `최신 데이터로 재분석`은 P2가 키움 시세 수집부터 다시 실행합니다. P1 실행은 시세 갱신에 필요하지 않습니다. 다만 테마/구성 종목 마스터 파일은 최초 1회 준비되어 있어야 합니다.

## API
- OAuth: `POST /oauth2/token`
- 시세: `POST /api/dostk/stkinfo`, api-id `ka10001`, body `{"stk_cd": "005930"}`
- 요청 간격 기본 0.25초(환경변수 `P2_KIWOOM_REQUEST_INTERVAL`로 조정 가능).
- 실전 호스트 기본 `https://api.kiwoom.com`; 모의는 `KIWOOM_API_HOST=https://mockapi.kiwoom.com` 환경변수로 지정.

## 저장
- 시세 스냅샷: `data/processed/project2_quotes/stock_quotes_*.csv` 및 JSON 메타데이터
- 테마 성과: `data/processed/theme_performance/theme_performance_*.csv`
- 인증 토큰은 파일로 저장하지 않습니다.

## 유의사항
- API 호출 실패 종목은 누락으로 표시하고 나머지 성공 종목으로 분석합니다. 전체 종목 실패 시 분석 실패로 종료합니다.
- P1 마스터 CSV는 테마 코드/이름 및 구성 종목 코드/이름을 얻는 용도로만 읽습니다. P1의 가격·등락률 값은 무시합니다.
- 본 패치는 P2 파일만 변경합니다. P1/P3와 기존 DB는 변경하지 않습니다.
