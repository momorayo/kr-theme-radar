# 프로젝트 1 — KR Theme Data Viewer v1.0

## 목적
키움 테마그룹(ka90001)과 각 테마 구성종목(ka90002)을 조회하는 로컬 전용 화면입니다.
투자 판단용 분석·로테이션 판정은 포함하지 않습니다.

## 설치
1. ZIP 안의 `project1` 폴더와 `run_project1.bat` 파일을 기존 `kr-theme-radar` 프로젝트 루트에 복사합니다.
2. 프로젝트 루트에 기존 인증 파일 두 개가 있는지 확인합니다.
   - `30279526_appkey.txt`
   - `30279526_secretkey.txt`
   인증 파일은 ZIP에 포함하지 않습니다.
3. 기존 수집 CSV가 `data/processed/theme_group_members_*.csv`에 있으면 바로 조회할 수 있습니다.
4. `run_project1.bat`을 실행합니다. 필요한 경우 requests를 자동 설치하고 서버 창을 별도로 연 뒤 브라우저에서 `http://127.0.0.1:8765`를 엽니다.

## 실행 환경
- Windows
- Python 3.12
- `requests` 패키지
- 키움 REST API 실전 인증 파일

최초 1회:
```powershell
py -3.12 -m pip install requests
```

## 화면 기능
- 테마 그룹 목록 및 테마명/코드 검색
- 테마 선택 후 구성 종목 표시
- 종목명/종목코드 검색
- 키움 응답의 현재가, 등락률, 거래량 표시
- 마지막 수집 시각과 데이터 수량 표시
- 최신 데이터 수집 버튼

## 데이터 및 안전 설계
- 그룹 목록은 검증된 `ka90001` 요청 스키마를 사용합니다.
- 구성 종목은 검증된 `ka90002` 요청 스키마를 사용합니다.
- 원본 API 응답은 `data/raw/kiwoom_theme_group/{run_id}` 아래에 보관합니다.
- 매 수집 결과는 `data/processed/theme_group_members_{run_id}.csv`로 보존합니다.
- 모든 테마 상세 수집이 성공한 경우에만 `theme_members_active.csv`를 원자적으로 교체합니다.
- 일부 테마 수집 실패 시 기존 활성 데이터는 유지합니다.
- API 토큰은 파일에 저장하거나 화면/로그에 출력하지 않습니다.
- 서버는 `127.0.0.1` 로컬 주소에서만 실행됩니다.

## 기존 데이터 우선순위
`theme_members_active.csv`가 있으면 이를 사용합니다. 없으면 `theme_group_members_*.csv` 중 가장 최근 파일을 읽습니다.
즉, 기존 프로젝트의 2026-12-09 수집 CSV를 복사하지 않아도 기존 경로에 있다면 조회됩니다.

## 이번 버전에서 하지 않는 것
- 등락률/거래대금 순위 분석
- 외국인·기관 수급 분석
- 신규 테마 자동 발굴
- 로테이션 상태 판정
- GitHub 업로드/배포
- 자동 스케줄링

## 문제 해결
- `requests` 오류: `py -3.12 -m pip install requests`
- 인증 파일 없음: 두 인증 파일이 프로젝트 루트에 있는지 확인
- 포트 사용 중: 브라우저에서 `127.0.0.1:8765` 접속이 안 되면 기존 서버를 종료하거나 포트를 변경
- 데이터가 안 보임: `data/processed/theme_group_members_*.csv` 파일 존재 확인
