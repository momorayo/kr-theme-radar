"""Point-in-time alignment; caller supplies observed exchange sessions."""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

def align_to_session(published_at: str, observed_sessions: list[date],
                     close_time: time = time(15, 30),
                     policy: str = "next_session") -> date:
    """
    Align publication time to a price session.
    `next_session`: any publication at/after close, weekends, holidays -> next observed session.
    `same_session_if_before_close`: before close -> same session, otherwise next.
    """
    if policy not in {"next_session", "same_session_if_before_close"}:
        raise ValueError("unknown alignment policy")
    dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("published_at must include timezone")
    local = dt.astimezone(KST)
    sessions = sorted(set(observed_sessions))
    if not sessions:
        raise ValueError("observed_sessions cannot be empty")

    if policy == "same_session_if_before_close" and local.date() in sessions and local.time() < close_time:
        return local.date()

    for session in sessions:
        if session > local.date():
            return session
    raise ValueError("no observed session after publication date; extend calendar")
