# kr-theme-radar 정리본 안내

## 정리 원칙
- 활성 실행 경로(project1, project2, project3), data, scripts, docs는 기존 상대경로를 유지했습니다.
- 과거 프로젝트3 스냅샷과 설치 패키지/구버전 설치 안내서를 archive 아래로 이동했습니다.
- 중복 파일은 삭제하지 않았습니다. 백업·재현 가능성을 위해 보존했습니다.
- API 키/Secret/.env는 포함하지 않는 것을 전제로 했습니다. 사용자가 별도 보관한다고 밝힌 인증 파일 3종은 이 정리본에 없습니다.
- DB/CSV/JSON 데이터와 키움 API 소스는 보존했습니다.
- 소스 코드 로직은 변경하지 않았습니다.

## 주요 폴더
- project1/: 키움 테마 데이터 수집 및 뷰어
- project2/: 테마 성과 분석
- project3/: 테마 상승 원인 분석
- data/: 원본·가공·프로젝트 데이터
- scripts/: 공통/키움 데이터 작업 스크립트
- archive/legacy_snapshots/: 과거 P3 스냅샷과 백업
- archive/install_packages/: 설치 ZIP
- archive/install_guides/: 버전별 설치 안내서
- archive/diagnostics/: 진단 응답 샘플

## 실행 경로
기존 루트 실행 파일을 유지했습니다.
- run_project1.bat -> project1/scripts/server.py (127.0.0.1:8765)
- run_project2.bat -> project2/scripts/server.py (127.0.0.1:8766)
- run_project3.bat -> project3/scripts/server.py (127.0.0.1:8767)

## 검증 결과
- ZIP 무결성: 통과
- Python 구문 컴파일(project1~3): 통과
- Project 3 단위 테스트: 40개 중 39개 통과, 1개 실패
  - 실패: tests/test_intelligence_persistence.py
  - 원인: 테스트는 analysis 최상위의 source_document를 기대하지만 저장 결과에 해당 키가 없어 KeyError 발생.
- 외부 API 실호출 및 실제 키움 인증은 인증정보 제외 상태이므로 실행하지 않았습니다.
- 프로젝트 1/2는 서버 프로세스/브라우저 UI 실구동 검증까지는 수행하지 않았습니다.

## 주의
이 폴더는 정리된 별도 복사본입니다. 원본 PC 폴더를 자동으로 교체하지 않았습니다.
기존 경로 참조를 보존하기 위해 활성 디렉터리의 이름과 위치는 바꾸지 않았습니다.
