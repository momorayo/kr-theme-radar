# KR Theme Radar 정리 및 키움 WebSocket 벤치마크 개선

작업일: 2026-12-15

## 1. 폴더 정리

- 루트 및 하위 `.pytest_cache`, `__pycache__`, `.pyc` 테스트/컴파일 캐시는 정리 대상입니다. 최종 ZIP에는 포함하지 않습니다.
- 현재 실행 경로에서 사용하지 않는 중첩 구버전 `project3/project3/`을 제거했습니다. 실행 BAT가 사용하는 `project3/scripts/`, `project3/web/`, `project3/tests/`는 유지했습니다.
- 활성 프로젝트 폴더의 `*_bk` 백업 파일을 제거했습니다. 별도 백업인 `project3-bk/`와 전체 `archive/`는 보존했습니다.
- 원본 데이터, P1/P2/P3 코드, 토스 캐시/결과, SQLite 데이터, 키움 레거시 소스/원본 데이터는 삭제하지 않았습니다.
- `.gitignore`에 로컬 WebSocket 벤치마크 결과 폴더를 추가했습니다.

## 2. 키움 WebSocket 테스트 개선

- 입력 CSV 우선순위를 현재 운영 공급자인 `data/processed/toss_quotes/`로 변경했습니다.
- Toss CSV가 없을 때만 과거 `data/processed/project2_quotes/`를 fallback으로 사용합니다.
- T10/T30/T50/T100을 각각 독립 WebSocket 연결로 테스트하도록 개선했습니다.
- 등록 승인 시점부터 대기시간을 계산합니다(기본 20초).
- 로그인 성공, 등록 승인, 실제 수신 종목 수/비율, 첫 수신 지연, 미수신 종목을 기록합니다.
- JSON 요약, 범위별 CSV 요약, 종목별 상세 CSV를 저장합니다.
- 인증은 환경변수, `.env`, 로컬 키 파일 순서로 확인합니다. 키 파일은 ZIP에 포함하지 않습니다.
- 읽기 전용이며 주문/매매 기능은 없습니다.

## 3. P2 계측 및 테스트 안정성 수정

- `TossClient.get()`의 요청 계측 결과가 성공 시 중복 append되던 문제를 수정했습니다.
- 요청별 재시도 수, rate limiter 대기시간, HTTP 누적시간, 클라이언트 총 소요시간을 계측 결과에 추가했습니다.
- `theme_scope_collector`가 계측 객체가 없는 테스트용 클라이언트에서도 정상 동작하도록 계측 필드를 안전하게 읽도록 보완했습니다.
- `pytest.ini`에 현재 활성 테스트 경로만 지정해 과거 archive/중복 P3 테스트가 전체 테스트 수집을 방해하지 않도록 했습니다.
- 과거 Kiwoom P2 설치/설명 문서에는 구버전 기록임을 표시하고 현재 Toss 운영 문서를 안내했습니다.

## 4. 수정/추가 파일

- `kiwoom_ws_quote_test/test_kiwoom_ws_quotes.py`
- `kiwoom_ws_quote_test/requirements.txt`
- `kiwoom_ws_quote_test/install_websocket_test.bat`
- `kiwoom_ws_quote_test/run_websocket_test.bat`
- `kiwoom_ws_quote_test/README.txt`
- `project2/scripts/theme_scope_collector.py`
- `project1/scripts/toss_client.py`
- `project2/tests/test_toss_request_metrics.py`
- `project2/tests/test_ws_benchmark_helpers.py` (신규)
- `project2/README_P2_INDEPENDENT_QUOTES.md`
- `project2/README_P2_SCOPE_BUTTONS_v0.8.0.md` (구버전 표시)
- `project2/INSTALL_P2_SCOPE_BUTTONS_v0.8.0.txt` (구버전 표시)
- `project2/README_P2_RANK_PAGINATION_v0.8.1.md` (구버전 표시)
- `project2/INSTALL_P2_RANK_PAGINATION_v0.8.1.txt` (구버전 표시)
- `P2_INDEPENDENT_QUOTES_UPDATE_20261214.md` (구버전 표시)
- `INSTALL_P2_TIMING_DIAGNOSTICS.txt` (구버전 표시)
- `README_TOSS_MIGRATION.md`
- `.gitignore`
- `pytest.ini`

## 5. 검증

- `python -m pytest -q`: **79 passed**
- 활성 Python 코드 `compileall`: 성공
- WebSocket 테스트 CLI `--help`: 성공
- 최신 P2-T 입력 CSV 확인: `data/processed/toss_quotes/stock_quotes_20261215_152916.csv`
- 해당 CSV의 고유 종목 수: **147개** (T10/T30/T50/T100 테스트 입력 수량 충족)

## 6. 미실행 항목

실제 키움 WebSocket 로그인/등록/체결 수신 테스트는 이 실행 환경에 키움 인증정보가 없으므로 수행하지 않았습니다. 오빠 PC에서 키움 인증정보가 설정된 상태로 장중 `kiwoom_ws_quote_test/run_websocket_test.bat`을 실행해야 실제 수신 성능을 측정할 수 있습니다.
