# P3 테마 키워드 사전 통합 패치 v0.3

기준 소스: 2026-12-10 대화에 첨부된 `kr-theme-radar(1).zip` + `kr-theme-radar_p3_naver_hub_update.zip`의 P3 소스.

## 변경 파일
- `project3/scripts/theme_dictionary.py` : JSON 사전 읽기 전용 로더
- `project3/scripts/server.py` : 테마별 키워드 최대 3개를 독립 검색하고 API health에 사전 상태 표시
- `project3/scripts/analyzer.py` : 테마 키워드 일치 근거 표시, 회사명 단독 검색 결과는 HIGH로 판정하지 않도록 제한
- `project3/tests/test_core.py` : 신규 회귀 테스트 추가
- `data/project3/theme_keyword_dictionary.json` : 142개 테마 키워드 사전

## 주의 및 한계
- 사전은 `0.2-candidate`, `NOT_FOR_PRODUCTION` 상태다. 142개 테마의 키워드는 초안이며 회사별 사업 연관성은 미검증이다. 4개 테마만 공개 웹 표본으로 일부 보정됐다.
- NAVER API HUB 실계정 호출은 이 패치 테스트에서 실행하지 않았다. 기존 NAVER API HUB 호출 코드와 인증 헤더는 변경하지 않았다.
- 수집 시 테마 검색은 사전 검색어 최대 3회 + 기존 구성 종목별 검색을 수행하므로 기존 대비 뉴스 API 호출 수가 증가할 수 있다.
- DART 범위(상위 8개 종목, 최근 7일), DB 스키마, P1/P2, launcher, .env 및 API 키는 변경하지 않는다.
- 검색 결과는 관련성 후보이며 주가 움직임의 인과관계를 확정하지 않는다.

## 설치
프로젝트 루트에서 ZIP을 풀어 파일을 덮어쓰되, ZIP에 포함된 경로만 반영한다. 기존 `data/project3/catalyst.db`, `.env`, `data/cache/`, 인증 파일은 건드리지 않는다.

## 테스트
`project3` 폴더에서 `python -m unittest discover -s tests -v`
