from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def quote_timestamp_diagnostic(value: Any, collected_at: datetime) -> dict[str, Any]:
    """Measure source-timestamp age without assuming stale quotes are invalid.

    A last-trade timestamp can legitimately be old for illiquid or halted stocks.
    The diagnostic therefore reports age and parse status but never drops a quote.
    """
    if value is None or value == "":
        return {"timestamp_status": "missing", "timestamp_age_seconds": None}
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
            stamp = float(value)
            if stamp > 10_000_000_000:
                stamp /= 1000.0
            parsed = datetime.fromtimestamp(stamp, tz=timezone.utc).astimezone()
        else:
            raw = str(value).strip()
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=collected_at.tzinfo or datetime.now().astimezone().tzinfo)
            parsed = parsed.astimezone(collected_at.tzinfo or timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return {"timestamp_status": "invalid", "timestamp_age_seconds": None}

    age = (collected_at - parsed).total_seconds()
    if age < -60:
        status = "future"
    else:
        status = "valid"
    return {
        "timestamp_status": status,
        "timestamp_age_seconds": round(age, 1),
    }


def summarize_quote_freshness(quotes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    ages = [
        float(q["timestamp_age_seconds"])
        for q in quotes.values()
        if q.get("timestamp_age_seconds") is not None
        and q.get("timestamp_status") in {"valid", "future"}
    ]
    statuses = [q.get("timestamp_status", "missing") for q in quotes.values()]
    ages_sorted = sorted(ages)
    count = len(ages_sorted)
    median_age = None
    if count:
        middle = count // 2
        median_age = (
            ages_sorted[middle] if count % 2
            else (ages_sorted[middle - 1] + ages_sorted[middle]) / 2
        )
    return {
        "timestamp_valid_count": statuses.count("valid"),
        "timestamp_missing_count": statuses.count("missing"),
        "timestamp_invalid_count": statuses.count("invalid"),
        "timestamp_future_count": statuses.count("future"),
        "timestamp_age_min_seconds": round(ages_sorted[0], 1) if count else None,
        "timestamp_age_median_seconds": round(median_age, 1) if median_age is not None else None,
        "timestamp_age_max_seconds": round(ages_sorted[-1], 1) if count else None,
        "freshness_policy": "기준시각 나이 진단만 수행하며, 오래된 마지막 체결 시각만으로 시세를 제외하지 않습니다.",
    }
