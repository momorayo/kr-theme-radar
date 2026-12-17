KR Theme Catalyst Analyzer · Project 3 · v0.2
================================================

1. 목적
- P1의 테마-종목 CSV를 읽어 P3 전용 SQLite DB에 동기화합니다.
- 테마명 및 구성 종목명으로 뉴스 검색을 수행하고, 상장 종목의 DART 공시를 조회합니다.
- 키워드 기반 관련성 후보를 표시합니다. 주가 상승의 인과관계를 판정하는 기능은 아닙니다.

2. 설치 위치
- 기존 프로젝트 루트에 project3 폴더를 복사합니다.
- 기존 루트의 .gitignore, .env, .env.example 및 P1/P2 파일은 ZIP 내용으로 덮어쓰지 마세요.
- 기존 .gitignore에는 인증키 파일 규칙을 유지하고 아래 항목이 없다면 추가하세요.

  .env
  data/project3/*.db
  data/project3/*.db-wal
  data/project3/*.db-shm
  data/cache/
  __pycache__/
  *.pyc

3. 환경변수
기존 프로젝트 루트에 있는 .env 파일에 아래 변수를 설정합니다.

  DART_API_KEY=발급받은_OpenDART_인증키
  NAVER_CLIENT_ID=발급받은_NAVER_Client_ID
  NAVER_CLIENT_SECRET=발급받은_NAVER_Client_Secret
  # NAVER API HUB가 별도 엔드포인트를 안내한 경우에만 지정
  # NAVER_NEWS_API_URL=공식 안내받은_뉴스검색_API_URL

- 인증키를 채팅이나 GitHub에 올리지 마세요.
- .env 파일은 로컬에만 보관합니다.

4. 네이버 API 관련 주의
- v0.2는 기존 Search API의 인증 헤더와 기본 주소를 호환 어댑터로 유지합니다.
- NAVER API HUB가 기존 Search API와 다른 엔드포인트/인증 규격을 안내하는 경우, 공식 문서 또는 상담 답변을 확인한 뒤 NAVER_NEWS_API_URL 및 인증 방식을 맞춰야 합니다.
- NAVER API HUB 신규 발급정보로 실제 호출이 검증된 상태가 아닙니다. 기존 규격이 그대로 작동한다고 단정하지 않습니다.

5. 실행
- Python 3.12 권장
- 기존 프로젝트 가상환경 또는 Python 환경에 requests 설치
  python -m pip install -r project3/requirements.txt
- project3\run_project3.bat을 실행하거나 아래 명령으로 실행
  python project3/scripts/server.py
- 브라우저: http://127.0.0.1:8767
- 서버 터미널을 닫으면 로컬 서비스가 종료됩니다.

6. 주요 기능
- P1 데이터 동기화: data/processed/theme_members_active.csv 우선, 없으면 최신 theme_group_members_*.csv 사용
- 뉴스 검색: ① 테마명 직접 검색 ② 모든 구성 종목 개별 검색. 같은 기사는 중복 저장하지 않고 검색 경로·검색어를 분석 정보에 함께 기록
- DART 공시: 기존과 동일하게 최대 8개 구성 종목, 최근 7일 (뉴스 검색과 범위 구분)
- SQLite 중복 방지: 제공자 + URL/콘텐츠 해시
- 수집 상태: SUCCESS / PARTIAL / FAILED / EMPTY
- API 상태: /api/health, 수집 이력: /api/runs

7. 데이터 위치
- data/project3/catalyst.db
- data/cache/dart_corp_codes.json
- P1 원본 CSV 및 원본 아카이브는 수정하지 않습니다.

8. 검증
프로젝트 루트에서:
  python -m unittest discover -s project3/tests -v

실제 API 인증키를 이용한 네이버/DART 실시간 호출은 별도 검증이 필요합니다.


6. 테마 키워드 사전 연동 (통합 패치 v0.3)
- data/project3/theme_keyword_dictionary.json에 142개 테마 검색어 후보를 둡니다.
- project3/scripts/theme_dictionary.py는 읽기 전용 로더입니다.
- 뉴스 검색은 테마 직접 검색 1회 + 구성 종목별 검색을 수행하며, 기업 검색어에는 첫 번째 테마 검색어를 결합합니다.
- 사전의 기업별 사업 연관성은 UNVERIFIED / DRAFT_NEEDS_VALIDATION 상태입니다. 검색어는 검색 후보 생성에만 사용하며 관련성·인과관계를 확정하지 않습니다.
- /api/health에서 사전 로딩 여부·개수·버전을 확인할 수 있습니다.
- NAVER API HUB 실계정 호출 검증은 설치 후 별도로 수행해야 합니다.
