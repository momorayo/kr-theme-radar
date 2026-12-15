# KR Theme Radar · GitHub 운영판

## 자동 운영 구조
- GitHub Actions가 평일 KST 장중 30분 간격으로 T10/T30/T50을 순차 분석합니다.
- `workflow_dispatch`에서 T10/T30/T50 범위를 수동 실행할 수 있습니다.
- 동시 실행은 GitHub Actions concurrency 그룹으로 직렬화합니다.
- 섹터 구성 종목 캐시는 `data/cache/toss_sector_stocks`에 저장·커밋합니다.
- 결과 JSON은 `docs/data/`에 저장하고 GitHub Pages로 공개합니다.
- `.env`, OAuth 토큰 DB, 개인 인증정보는 저장소에 올리지 않습니다.

## GitHub Secrets 설정
Repository Settings → Secrets and variables → Actions → New repository secret:
- `TOSS_CLIENT_ID`
- `TOSS_CLIENT_SECRET`

## GitHub Pages 설정
Repository Settings → Pages → Build and deployment → Source를 **GitHub Actions**로 설정합니다.

## 최초 실행
Actions → KR Theme Radar → Run workflow → `T10,T30,T50` 선택.

## 주의
- GitHub Actions의 예약 실행은 정확한 분 단위 실행을 보장하지 않으며 지연될 수 있습니다.
- Toss API의 실제 rate limit은 공식 문서와 응답 헤더를 기준으로 조정해야 합니다.
- 결과 페이지는 공개되므로 민감한 정보나 인증정보를 포함하지 않습니다.
