KR Theme Radar P2 — KST Fix v0.10.2

적용 위치: 프로젝트 루트 기준 project2/scripts/member_return_collector.py
이 파일을 기존 파일에 덮어쓰세요. ZIP 루트에 파일을 풀면 안 됩니다.

수정: ZoneInfo/Asia/Seoul 호출 자체를 제거하고 UTC+09:00 고정 오프셋만 사용합니다.
한국은 연중 서머타임을 사용하지 않으므로 KST 날짜 계산에 동일하게 적용됩니다.

적용 후 P2 서버 프로세스를 완전히 종료한 뒤 재실행하세요.
실행 중인 Python 프로세스는 기존 모듈을 메모리에 유지할 수 있습니다.
