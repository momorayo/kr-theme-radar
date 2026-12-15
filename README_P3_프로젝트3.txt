PROJECT 3 · Theme Catalyst Analyzer v0.1
========================================

목표
- P1에서 수집한 테마/구성 종목 CSV를 읽는다.
- 선택한 테마와 구성 종목을 기준으로 네이버 뉴스 및 OpenDART 공시를 검색한다.
- 뉴스/공시 후보를 테마별로 저장하고 키워드 기반 관련도 분류를 수행한다.
- 원인 근거가 부족하면 '원인 미확인'으로 표시한다.

설치
1. ZIP을 기존 kr-theme-radar 폴더에 압축 해제한다. project3/, docs/, run_project3.bat 등이 기존 루트에 바로 병합된다.
2. .env.example을 복사해 프로젝트 루트에 .env로 저장한다.
3. NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 입력.
4. 공시까지 사용하려면 DART_API_KEY 입력.
5. run_project3.bat 실행.
6. 브라우저에서 http://127.0.0.1:8767 접속.

API 키 발급
- 네이버 뉴스 검색 API: https://developers.naver.com/docs/serviceapi/search/news/news.md
- OpenDART: https://opendart.fss.or.kr/

데이터 연결
- data/processed/theme_members_active.csv가 있으면 우선 사용한다.
- 없으면 data/processed/theme_group_members_*.csv 중 가장 최근 파일을 사용한다.
- P1에서 새 데이터를 수집한 뒤 P3의 'P1 데이터 동기화'를 누르면 최신 구성 종목이 반영된다.
- P3는 P1/P2 원본을 수정하지 않는다.
- P3 전용 SQLite: data/project3/catalyst.db
- DART 기업코드 캐시: data/cache/dart_corp_codes.json

현재 구현 범위 및 한계
- 뉴스 검색은 선택한 테마명 + 구성 종목 최대 8개를 검색한다.
- DART는 구성 종목 최대 8개에 대해 최근 7일 공시를 검색한다.
- 검색 결과의 제목/설명 키워드로 관련도를 분류한다.
- 관련도 HIGH/MEDIUM/LOW는 검색 후보의 연관성 점수이며, 주가 상승의 인과관계나 신뢰확률이 아니다.
- 이 버전은 과거 시세 시계열과 뉴스 발표 시각을 정밀 대조하지 않는다.
- '수급성 상승' 판정은 하지 않는다. 수급 데이터가 아직 없기 때문이다.
- 네이버 뉴스 검색 API는 검색 결과 메타데이터를 제공하며 기사 원문 전체를 제공하는 API가 아니다.
- 뉴스 검색 API의 공식 안내상 하루 호출 한도는 25,000회이며, 실제 계정 정책을 확인해야 한다.
- DART는 인증키와 기업코드 매핑이 필요하다.
- 뉴스/공시 수집 실패와 검색 결과 0건은 구분해 로그/화면에서 확인해야 한다.

보안
- .env에는 API 키를 입력하고 GitHub에 절대 커밋하지 않는다.
- .env.example만 공유 가능하다.
- 서버는 127.0.0.1에만 바인딩한다.

다음 개선 후보
- P2 상세 화면과 안전하게 연결
- KRX/Naver 기반 과거 주가 시계열 연동
- 뉴스 발표 시각 전후 주가 반응 분석
- 기사 중복/전재 그룹핑
- 출처 신뢰도와 원문 접근 가능 여부 표시
- AI 요약은 원문 접근 가능한 자료에 한해 근거 문장과 함께 수행
