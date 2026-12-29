# P2 구성 종목 등락률 및 분석 지표 보강

## 반영 내용
- 구성 종목별 `change_pct` 필드를 추가하고 하단 상세 표에 개별 등락률을 표시합니다.
- 시세 기준시각은 `YYYY-MM-DD HH:MM` 형식으로 초를 제외합니다.
- 구성 종목 등락률 데이터가 확보되는 경우 테마별 평균·중앙값, 상승/하락/보합 수, 상승 비율, 최고/최저 종목을 계산합니다.
- Toss 공식 섹터 등락률과 공식 순위는 기존 레이더 기준으로 유지하고, 구성 종목 통계와 분리합니다.
- CSV에도 구성 종목 성과 통계를 추가합니다.

## 중요한 데이터 제약
2026-12-15에 제공된 실제 Toss `GET /api/v1/prices` 샘플은 `symbol`, `timestamp`, `lastPrice`, `currency`만 포함했습니다. 이 응답에는 개별 종목 등락률이나 전일 종가가 없으므로 현재 확인된 응답만으로는 정확한 개별 등락률을 계산할 수 없습니다.

따라서 이 패치는 다음 필드가 실제 응답에 존재할 때만 등락률을 산출합니다.
- 등락률: `changePct`, `changePercent`, `changePercentage`, `fluctuationRate`, `priceChangeRatePct`
- 비율형 등락률: `changeRate`, `change_rate`, `flu_rt` (비율을 %로 변환)
- 전일 종가 기반: `previousClose`, `prevClose`, `previous_close`, `basePrice`, `priorClose`

위 필드가 없는 종목은 `—`로 표시하며, 현재가만으로 등락률을 추정하지 않습니다. 현재 Toss 응답이 계속 동일하다면 실제 등락률을 채우려면 별도의 검증된 시세 데이터 소스(예: 승인된 KIS/키움 연동 또는 다른 허용된 제공자)가 필요합니다. 새 공급자 연결은 이 패치에 포함하지 않았습니다.

## 수정 파일
- `project2/scripts/quote_collector.py`
- `project2/scripts/analyzer.py`
- `project2/web/performance.html`
- `project2/tests/test_p2_member_returns.py` (신규)

## 설치
프로젝트 루트에 ZIP을 풀어 기존 파일을 덮어씁니다. 기존 `.env`, 인증정보, DB, 캐시 파일은 변경하지 않습니다. 설치 후 P2 서버를 완전히 종료하고 `run_project2.bat`으로 다시 실행합니다.

## 검증
`python -m pytest project2/tests -q` 실행 결과 26 passed. UI JavaScript 문법 검사도 통과했습니다.
