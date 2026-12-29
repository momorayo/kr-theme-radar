from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any

KST = timezone(timedelta(hours=9), name="KST")
REGULAR_OPEN = time(9, 0)
REGULAR_CLOSE = time(15, 30)


def validate_session_label(session_type: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Reject obvious label/time mismatches; market calendar status stays unverified."""
    if session_type not in {"intraday", "after_hours"}:
        raise ValueError("session_type은 intraday 또는 after_hours여야 합니다.")
    observed = now or datetime.now(KST)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=KST)
    observed = observed.astimezone(KST)
    weekday = observed.weekday() < 5
    inside_regular_window = weekday and REGULAR_OPEN <= observed.time() < REGULAR_CLOSE

    if session_type == "intraday" and not inside_regular_window:
        raise ValueError("intraday 라벨은 평일 정규장 시간대에만 허용됩니다.")
    if session_type == "after_hours" and inside_regular_window:
        raise ValueError("정규장 시간대에는 after_hours 라벨을 사용할 수 없습니다.")

    return {
        "session_type": session_type,
        "observed_at": observed.isoformat(timespec="seconds"),
        "label_time_check": "consistent_with_regular_hours",
        "market_state": "unverified",
        "market_calendar_checked": False,
        "verification_note": "휴장일, 임시 거래시간 및 실제 체결 상태는 달력/API 없이 확인하지 않았습니다.",
    }
