# Project 02 — 독립 시세 수집 및 테마 성과 분석 엔진

## 현재 운영 기준 (2026-12-15)

- 테마 랭킹 및 구성 종목: Toss Invest API
- 종목 현재가: Toss Invest `GET /api/v1/prices`
- P2는 P1의 가격·등락률 값을 사용하지 않고, 선택한 토스 테마 구성 종목을 대상으로 직접 시세를 수집합니다.
- P1은 테마/구성 종목 기준정보를 제공하는 역할입니다. 시세 갱신을 위해 P1을 매번 다시 실행할 필요는 없습니다.

## 실행

1. 프로젝트 루트 `.env`에 `TOSS_CLIENT_ID`, `TOSS_CLIENT_SECRET`을 설정합니다.
2. `run_project2.bat` 실행 후 `http://127.0.0.1:8766` 접속.
3. T10/T30/T50/ALL 중 범위를 선택해 분석합니다.

## API 및 수집 범위

- 랭킹: `GET /api/v1/sectors/rankings` (`type=TOP_GAINERS`, `marketCountry=KR`, `duration=1d`)
- 테마 구성 종목: `GET /api/v1/sectors/{sectorId}/stocks?marketCountry=KR`
- 현재가: `GET /api/v1/prices?symbols=...` (최대 200개 심볼씩 분할)
- T10/T30/T50은 랭킹 응답 상위 10/30/50개 테마, ALL은 해당 랭킹 응답 전체(최대 100개)입니다.

## 데이터 정확성

- 토스 공식 섹터 랭킹 응답 순서를 테마 순위로 유지합니다.
- `/api/v1/prices`가 제공하지 않는 종목별 등락률·거래량을 현재가만으로 임의 생성하지 않습니다.
- 종목별 일간 수익률 통계는 응답에 변화율 또는 전일 종가가 실제 포함된 경우에만 계산합니다.
- 랭킹 원본 JSON, 시세 CSV/JSON, 분석 결과 CSV를 실행별로 보존합니다.

## 키움 WebSocket 별도 성능 실험

키움은 현재 P2의 기본 시세 공급자가 아닙니다. `../kiwoom_ws_quote_test/`는 토스 테마 레이더와 분리된 읽기 전용 실험 도구로, 동일한 P2 구성 종목 CSV를 입력받아 키움 0B 체결 스트림의 등록 및 실제 수신량을 비교합니다.

- 범위: T10/T30/T50/T100 (각각 독립 WebSocket 연결)
- 기본 대기: 등록 승인 후 20초
- 인증: `KIWOOM_APP_KEY`, `KIWOOM_APP_SECRET` 환경변수 또는 프로젝트 루트의 로컬 키 파일
- 결과: `data/processed/websocket_test/`
- 주문/매매 기능은 포함하지 않습니다.

키움 WebSocket 등록 승인과 모든 종목의 체결 수신은 별개입니다. 장 종료 후 또는 체결이 발생하지 않은 종목은 수신되지 않을 수 있습니다.
