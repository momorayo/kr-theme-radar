KR Theme Radar P3 — 키워드 사전 연동 패치 v0.2

포함 파일
- project3/scripts/server.py (테마 사전 기반 검색으로 변경)
- project3/scripts/theme_dictionary.py (신규 사전 로더)
- data/project3/theme_keyword_dictionary.json (142개 테마 사전 v0.2 후보)

설치
1) P3 서버를 종료합니다.
2) 기존 project3/scripts/server.py를 별도 백업합니다.
3) ZIP 안의 project3/scripts/server.py와 theme_dictionary.py를 기존 프로젝트의 같은 위치에 복사합니다.
4) data/project3/theme_keyword_dictionary.json을 프로젝트 루트의 data/project3/에 복사합니다.
5) P3를 실행하고 테마 1개로 수집 테스트를 합니다.

주의
- 이 패치는 project3/scripts/providers.py, storage.py, 웹 UI, DB, .env, P1/P2 파일을 수정하지 않습니다.
- 검색 호출 정책: 테마 직접 검색 1회 + 구성종목별 검색 각 1회. 회사명+대표 테마 키워드 조합이 0건일 때만 회사명 단독 보완 검색을 추가합니다. 따라서 기존보다 검색 호출이 늘 수 있습니다.
- 사전의 142개 테마는 후보 초안입니다. 회사별 실제 사업 연관성은 UNVERIFIED이며, P3에 연결해도 뉴스의 테마 관련성/인과관계가 자동 확정되는 것은 아닙니다.
- 현재 v0.2 후보는 공개 웹 표본 4개만 개선했고 NAVER API HUB 실측 검증은 하지 않았습니다. 운영 전 소수 테마 테스트를 권장합니다.
- 사전이 없거나 읽기 실패 시 내부 테마명/회사명 검색으로 자동 fallback 합니다.
