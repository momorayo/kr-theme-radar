# KR Theme Rotation Engine v0.1

## 목적
Kiwoom `ka90002` 단일 스냅샷과 KRX 종목명 대조 결과를 이용해
종목 마스터, 별칭 검토 대기열, 테마별 기초 지표를 생성한다.

## 식별·명칭 원칙
- `stock_code`가 기본 식별자다.
- `kiwoom_name`은 키움 원본 표시명으로 보존한다.
- `krx_name`은 KRX 공식 명칭으로 별도 보존한다.
- 이름 차이는 자동으로 통합하지 않는다. 별칭 검토 대기열에 넣는다.
- 한 종목의 복수 테마 소속을 모두 유지한다.
- 상장폐지/마스터 미매칭 종목도 원본 매핑에서 삭제하지 않는다.

## v0.1에서 계산하는 지표
- 테마 구성 종목 수
- 상승/하락/보합 종목 수
- 상승 breadth
- 동일가중 일간 수익률 평균 및 중앙값
- 누적 거래량(주), 거래량 중앙값
- 일간 수익률/상승 breadth/거래량 순위
- 단일 스냅샷 상태: POSITIVE_BROAD, POSITIVE_NARROW,
  NEGATIVE_BROAD, NEGATIVE_NARROW, FLAT_MIXED

단일 스냅샷 상태는 시계열 로테이션 라벨이 아니다.

## 계산하지 않는 지표
현재 원본에 데이터가 없거나 의미가 검증되지 않아 아래는 null로 둔다.
- 거래대금 및 5일 평균 대비 거래대금 증가율
- 외국인/기관 순매수
- KOSPI/KOSDAQ 대비 상대강도
- 20일/52주 신고가·신저가
- 시계열 기반 NEW_RISING, LEADING, BROADENING, NARROW_RALLY,
  COOLING, OUTFLOW_WATCH 전환 판정
- `dt_prft_rt_n` 기반 기간 수익률 (정확한 기간 정의 미확인)

거래량은 거래대금이 아니며, 가격 상승만으로 자금 유입이라고 표현하지 않는다.

## 실행
프로젝트 루트에서:
```powershell
py -3.12 .\scripts\build_theme_rotation_snapshot.py
```

기본 입력:
- `data/processed/kiwoom_theme_group/theme_group_members_canonical_*.csv`
- `data/processed/kiwoom_theme_group/krx_master_name_audit_*.csv`

가장 최근 수정된 파일을 자동 선택한다. 명시적으로 지정하려면:
```powershell
py -3.12 .\scripts\build_theme_rotation_snapshot.py `
  --canonical .\data\processed\kiwoom_theme_group\theme_group_members_canonical_20261209_121812.csv `
  --name-audit .\data\processed\kiwoom_theme_group\krx_master_name_audit_20261209.csv
```

출력:
- `data/processed/rotation_engine/theme_snapshot_metrics_v0_1.csv`
- `data/processed/rotation_engine/stock_master_v0_1.csv`
- `data/processed/rotation_engine/stock_alias_review_queue_v0_1.csv`
- `data/processed/rotation_engine/stock_theme_mapping_v0_1.csv`
- `data/processed/rotation_engine/stock_membership_summary_v0_1.csv`
- `data/processed/rotation_engine/rotation_engine_summary_v0_1.json`

## 데이터 품질 보호
- 입력 파일은 읽기 전용이다.
- 출력은 별도 폴더에 생성한다.
- 정확한 중복 테마-종목 쌍만 계산에서 1건으로 축약한다.
- 원본 897행과 고유 매핑 896행의 차이를 요약 JSON에 기록한다.
- 이름 차이를 종목 동일성 판단의 근거로 쓰지 않는다.
