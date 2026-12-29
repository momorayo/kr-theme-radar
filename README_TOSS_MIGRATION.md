# KR Theme Radar — Toss 전환판

## 운영 기준
- 기본 데이터 공급자: Toss Invest OpenAPI
- 키움 버전: `archive/kiwoom_legacy/`에 코드와 원본 데이터를 별도 보존
- 테마/종목 관계: 다대다. 중복 편입은 제거하지 않음.
- 토스 마스터 기준 데이터: `data/raw/toss/sector_master_20261215_092546.json`
- 활성 호환 CSV: `data/processed/toss/toss_theme_members_active.csv`

## 인증 설정
프로젝트 루트에 `.env`를 만들거나 Windows 환경변수로 다음 값을 설정:
- `TOSS_CLIENT_ID`
- `TOSS_CLIENT_SECRET`

`.env.example`을 참고. 실제 키/Secret은 저장소나 ZIP에 넣지 말 것.

## 실행
- `run_project1.bat`: 토스 테마 마스터 조회/갱신 UI (8765)
- `run_project2.bat`: 토스 테마 랭킹 및 시세 분석 (8766)
- `run_project3.bat`: 테마 뉴스·공시 분석 (8767)

## 검증 상태 / 중요 제한
1. 2026-12-15 사용자 실행 결과로 토스 `/api/v1/sectors`, `/api/v1/sectors/{sectorId}/stocks` 데이터 300개 테마, 7,908개 소속행, 2,440개 고유 종목을 확보함. 16개 빈 테마도 보존함.
2. 토스 `/api/v1/prices`는 사용자 계정에서 47종목 일괄 조회 0.410초, 47/47 수신으로 사전 검증됨. timestamp 최신성은 실제 장중 재검증 필요.
3. P2 섹터 랭킹 필수 파라미터는 공식 섹터 API 안내를 대조해 `type=TOP_GAINERS`, `marketCountry=KR`, `duration=1d`로 반영함. 랭킹은 최대 100개이며, T10/T30/T50은 응답 상위 N개를 선택함. 실제 계정에서 P2 랭킹 호출과 응답은 다음 사용자 실행 때 최종 확인 필요.
4. P2는 선택된 상위 테마의 구성 종목만 조회하고, 그 종목들의 현재가만 조회함. 전체 2,440개 종목을 분석하지 않음. `/api/v1/prices`에서 확인되지 않는 종목별 등락률·거래량은 생성하지 않음.
5. 섹터 원본 응답을 별도 보존하고 `parent_sector_id`를 활성 CSV에 보완함. `market` 구분은 여전히 원본에서 확인되지 않아 비워둠.
6. 이 작업 환경에는 오빠의 토스 인증정보가 없으므로 실제 API 실호출은 수행하지 않음. 테스트는 모의 응답 기반으로 수행함.

## 보존
기존 키움 관련 프로젝트1·2 소스, 키움 WebSocket 테스트, 키움 원본/가공 테마 데이터와 과거 P2 시세 결과는 `archive/kiwoom_legacy/`에 복사 보존. 기존 `project3`의 뉴스/공시 분석 코드는 유지하되 입력 테마 마스터를 토스 CSV로 전환.


## P2 토스 테마 레이더 수정 (2026-12-15)

- 테마 순위는 `GET /api/v1/sectors/rankings`를 사용합니다. 필수 파라미터는 `type=TOP_GAINERS`, `marketCountry=KR`, `duration=1d`입니다.
- T10/T30/T50은 토스 섹터 랭킹 응답의 상위 N개만 선택합니다. `전체 랭킹(ALL)`은 토스 섹터 랭킹 응답 전체(최대 100개)를 뜻하며, 300개 분류 전체 스캔이 아닙니다.
- 선택된 테마의 구성 종목만 `/api/v1/sectors/{sectorId}/stocks`로 조회합니다.
- 해당 선택 테마 구성 종목의 현재가만 `/api/v1/prices`로 조회하며, 최대 200개씩 묶습니다. 2,440개 전체 종목을 대상으로 시세 수집하지 않습니다.
- 테마의 기간 등락률과 거래대금은 섹터 랭킹 응답값을 사용합니다. 종목 현재가 API는 현재가와 timestamp만 제공하므로, 종목별 등락률·거래량을 임의 계산하지 않습니다.
- 중복 종목은 현재가를 한 번만 조회하되, 각 테마의 구성 종목에는 그대로 남깁니다.
- API 오류 시 HTTP 상태와 응답 본문을 로그에 남기도록 TossClient를 보강했습니다.

## 키움 WebSocket 별도 성능 실험 (P2-T와 분리)
- `kiwoom_ws_quote_test/run_websocket_test.bat`는 최신 P2-T 토스 시세 CSV를 읽어 키움 0B 체결 스트림을 T10/T30/T50/T100 범위별로 독립 테스트합니다.
- 테스트 결과는 `data/processed/websocket_test/`에 요약 JSON/CSV와 종목별 수신 상세 CSV로 저장됩니다.
- 이 실험은 읽기 전용이며 P2-T의 기본 시세 공급자를 키움으로 변경하지 않습니다.
- 키움 인증은 `KIWOOM_APP_KEY`, `KIWOOM_APP_SECRET` 환경변수, `.env`, 또는 프로젝트 루트의 로컬 키 파일을 지원합니다. 인증정보는 ZIP/저장소에 포함하지 마세요.
