KR Theme Radar - 원본 검증 및 KRX 종목 마스터 대조

1) validate_theme_source_and_krx_master.py 파일을 프로젝트의 scripts 폴더에 복사합니다.
   예: F:\정리 폴더\개발\kr-theme-radar\scripts\

2) KRX 데이터마켓플레이스에서 '주식 > 종목정보 > 전종목 기본정보'를 CSV로 내려받아
   아래 폴더에 넣습니다. (아직 CSV가 없으면 이 단계는 건너뛰어도 됩니다.)
   data\raw\krx_stock_master\

3) PowerShell에서 프로젝트 폴더로 이동한 뒤 실행합니다.
   py -3.12 .\scripts\validate_theme_source_and_krx_master.py

4) 결과는 data\processed\kiwoom_theme_group\ 에 생성됩니다.
   - ka90002_raw_rows_diagnostic_*.csv
   - ka90002_unique_stock_theme_mapping_*.csv
   - ka90002_unique_stocks_for_krx_match_*.csv
   - ka90002_direction_sign_check_*.csv
   - ka90002_quote_magnitude_check_*.csv
   - krx_master_crosscheck_*.csv (KRX CSV를 넣은 경우)
   - theme_source_validation_summary_*.json

주의:
- 원본 JSON은 읽기만 하며 수정하지 않습니다.
- sel_bid / buy_bid의 부호를 상승·하락 방향으로 해석하지 않습니다.
- 호가 절댓값과 현재가 절댓값의 차이는 단순 진단치이며, 동시점 호가 유효성을 확정하지 않습니다.
- KRX CSV는 공식 KRX 데이터마켓플레이스의 '전종목 기본정보' 자료를 사용하세요.
- 인증키/토큰은 필요하지 않으며 스크립트에 입력하지 않습니다.
