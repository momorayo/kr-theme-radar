# Project 2 — Toss Theme Radar

## 역할

P2는 2,440개 전체 종목 분석기가 아닙니다. 토스의 공식 섹터 랭킹에서 상위 테마와 구성 종목을 선택하고, 키움 REST API에서 선택된 종목의 KRX 현재가를 조회합니다.

## 랭킹 기준

- Endpoint: `GET /api/v1/sectors/rankings`
- `type=TOP_GAINERS`
- `marketCountry=KR`
- `duration=1d`
- T10/T30/T50: 응답 순위 상위 10/30/50개 테마
- ALL: 섹터 랭킹 응답 전체(최대 100개). 300개 섹터 마스터 전체를 뜻하지 않습니다.

## 선택 테마 처리

1. 선택한 상위 테마만 `GET /api/v1/sectors/{sectorId}/stocks?marketCountry=KR`로 구성 종목 조회
2. 선택 테마 구성 종목만 중복 제거해 키움 `POST /api/dostk/stkinfo` (`api-id: ka10001`)로 조회
3. 키움 현재가 요청은 KRX 6자리 종목코드만 사용하며 종목별로 호출
4. 중복 종목 시세는 한 번만 요청하지만 원래 속한 모든 테마에 연결 유지
5. 테마 기간 등락률과 거래대금은 섹터 랭킹 응답을 사용
6. 구성 종목 화면은 현재가, API 제공 등락률, 원본 시세 시각, 로컬 수신 시각을 구분해 표시

## 데이터 정확성 원칙

- 토스 공식 섹터 랭킹 응답 순서를 테마 순위로 사용합니다. 별도의 종목 평균으로 공식 순위를 덮어쓰지 않습니다.
- 키움 응답 `cur_prc`는 부호를 가격 크기로 정규화하고, `flu_rt`는 API가 반환한 부호 있는 등락률(퍼센트 포인트)로 사용합니다.
- `ka10001` 응답에 문서화된 원본 시세 시각이 없어 `source_timestamp`는 null로 둡니다. 로컬 `received_at`은 수신 및 기록 용도이며 신선도나 거래일 판정에 사용하지 않습니다.
- 별도 시장 기준일이 확인되지 않는 종목은 전일 종가 사전수집에서 제외합니다. Toss 캔들 조회와 기존 일봉 기준 수익률 경로는 유지합니다.
- 랭킹 원본 JSON과 시세 CSV/JSON을 실행별로 저장하며 API 응답 본문과 인증정보는 오류 결과에 저장하지 않습니다.

## 실행

프로젝트 루트에서 `run_project2.bat` 실행 후 T10/T30/T50/전체 랭킹 중 선택합니다. Toss 인증은 `.env`의 `TOSS_CLIENT_ID`, `TOSS_CLIENT_SECRET`을 사용합니다. 종목 시세는 LS증권 OpenAPI를 사용하며 `LS_APP_KEY`, `LS_APP_SECRET` 환경변수가 필요합니다. 자세한 내용은 `README_P2_LS.md`를 확인하세요.

## Toss API 429 대응 및 구성 종목 캐시

- Toss GET 요청에서 HTTP 429가 발생하면 최대 4회 재시도합니다(최초 요청 포함 최대 5회). `Retry-After` 헤더가 있으면 우선 적용하고, 없으면 지수형 대기(1.5초부터 증가)를 사용합니다.
- T10/T30/T50의 섹터 구성 종목 조회는 순차 실행합니다.
- 성공한 섹터 구성 종목은 `data/cache/toss_sector_stocks/`에 저장하며 기본 6시간 동안 재사용합니다. 실패한 응답은 캐시하지 않으므로 다음 실행에서 다시 조회합니다.
- 캐시 파일은 프로젝트 로컬 데이터이며 API 원본 인증정보를 저장하지 않습니다.
- 실행 로그의 `[TOSS-RETRY]`는 재시도, `[P2-TIMING]`은 호출 및 캐시 집계를 나타냅니다.


## v0.4 — Toss 공용 RateLimiter

- 모든 `TossClient` 인스턴스와 별도 프로세스가 프로젝트 공용 SQLite DB(`data/runtime/toss_rate_limit.sqlite3`)를 공유합니다. OAuth access token도 DB에 공유 캐시해 다중 프로세스의 중복 토큰 발급을 방지합니다. Toss 문서상 같은 client의 새 토큰 발급은 이전 토큰을 즉시 무효화하므로 이 처리가 중요합니다.
- 기본 클라이언트 안전 간격은 `TOSS_RATE_MIN_INTERVAL_SECONDS=0.25`입니다. 이는 Toss가 공표한 한도가 아니라, 응답 헤더 기반 제어가 시작되기 전의 보수적 로컬 간격입니다.
- `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` 원문을 요청 이벤트에 기록합니다.
- `429` 응답 시 `Retry-After`를 우선하고, 없으면 `X-RateLimit-Reset`, 둘 다 없으면 지수 백오프를 적용합니다. 작은 jitter를 추가하고 동일 Rate Limits Group의 다른 프로세스에도 cooldown을 공유합니다.
- 요청 이벤트에는 시각, PID, work_id, 시도 번호, HTTP 상태, requestId(응답 JSON 또는 헤더), 엔드포인트, 그룹, 경과시간, 네 헤더가 저장됩니다.
- Toss 공개 OpenAPI에서 확인되는 `/api/v1/prices`는 `MARKET_DATA`, `/api/v1/candles`는 `MARKET_DATA_CHART`로 분리합니다. 현재 공개 OpenAPI JSON에서 레이더가 사용하는 `/api/v1/sectors...` 및 `/api/v1/sectors/rankings`의 그룹을 확인하지 못해 `SECTOR_DATA_UNSPECIFIED`라는 로컬 공용 버킷으로 격리했습니다. 이는 Toss의 공식 그룹 명칭이 아닙니다.
- 제한기 상태와 로그는 로컬 운영 데이터이며 Git에 커밋하지 않습니다.

환경변수(선택):
```ini
TOSS_RATE_MIN_INTERVAL_SECONDS=0.25
TOSS_RATE_LIMIT_DB=data/runtime/toss_rate_limit.sqlite3
```

테스트는 Mock 응답과 여러 스레드의 공용 DB 경쟁을 사용하며, 운영 API에 과부하를 주지 않습니다.

## v0.4.1 — SQLite 잠금 수정

- OAuth 토큰 발급 네트워크 호출이 SQLite `BEGIN IMMEDIATE` 트랜잭션 안에서 실행되던 교착 원인을 수정했습니다. 이제 DB에는 짧은 갱신 lease만 기록하고, 실제 HTTP 호출은 트랜잭션 밖에서 실행합니다.
- WAL 모드와 짧은 쓰기 트랜잭션을 적용하고, SQLITE_BUSY/locked에 대해 제한된 재시도를 추가했습니다.
- DB 연결을 모든 경로에서 명시적으로 닫도록 정리했습니다.
- 같은 DB를 사용하는 프로세스가 동시에 OAuth 토큰을 요청하는 회귀 테스트를 추가했습니다.
