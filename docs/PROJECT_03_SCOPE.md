# PROJECT 3 — Theme Catalyst Analyzer

## 역할
P1의 테마 구성 데이터와 외부 뉴스/공시 자료를 연결하여 테마별 상승 원인 후보를 탐색한다. 본 모듈은 원인 후보를 제시하며, 가격 상승의 인과관계를 자동 확정하지 않는다.

## 입력 계약
P1 processed CSV:
- thema_grp_cd
- thema_nm
- stk_cd
- stk_nm
- flu_rt (참고용 현재 등락률; 역사적 가격 시계열 아님)

## 데이터 공급원
1. NAVER News Search API
   - 공식 REST API, JSON 결과
   - query/display/sort=date
   - 기사 제목, 설명, 링크, pubDate
   - 검색 결과 메타데이터이며 원문 전문 제공이 아님
2. OpenDART
   - 공시 검색 list.json
   - corp_code + 날짜 범위로 공시 검색
   - corpCode.xml에서 stock_code ↔ corp_code 매핑

## 분석 파이프라인
1. P1 CSV 동기화
2. 선택 테마의 테마명 및 구성 종목명 쿼리 생성
3. 뉴스 검색 및 최근 공시 수집
4. URL 기준 중복 제거
5. 테마명/종목명/촉매 키워드 일치 점수 계산
6. SQLite에 원문 메타데이터 및 분석 근거 저장
7. UI에 후보와 원문 링크 표시

## 상태 정책
- 원인 후보 확인: 관련도 HIGH 자료 존재
- 유력 후보 존재: MEDIUM 자료 존재
- 원인 미확인: 자료가 없거나 LOW만 존재
- 수집 실패는 별도 오류로 표시

## 중요한 제한
- 관련도 점수는 인과관계 신뢰도 점수가 아니다.
- 발표 시각과 주가 반응 대조 기능은 후속 단계다.
- 현재 가격 CSV의 flu_rt만으로 뉴스 전후 수익률을 계산하지 않는다.
- 외국인/기관 수급이 없는 상태에서 수급성 상승이라고 표시하지 않는다.

## NAVER API HUB 적용 규격
- Base URL: https://naverapihub.apigw.ntruss.com
- News URI: GET /search/v1/news
- 인증: X-NCP-APIGW-API-KEY-ID, X-NCP-APIGW-API-KEY
- 쿼리: query, display, start, sort=date, format=json
- 검색 API 일일 호출 한도: 25,000회 (공식 문서 기준)
- 현재 수집은 테마 상세 화면의 수동 버튼으로 실행한다. 테마 등락률 자동 감시·자동 수집 스케줄러는 아직 구현 범위 밖이다.
- 뉴스는 테마명 1회 + 구성 종목 전체 개별 검색을 수행하므로 테마 구성 종목 수에 따라 호출량이 달라진다.
