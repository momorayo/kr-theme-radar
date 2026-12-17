"""Strict, dependency-free event schema for P3."""
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any

EVENT_TYPES = {
    "earnings", "guidance", "contract", "product", "regulation",
    "litigation", "capital", "supply_chain", "macro", "cybersecurity",
    "management", "other",
}
DIRECTIONS = {-1, 0, 1}
HORIZONS = {"intraday", "short", "medium", "long", "unknown"}

@dataclass(frozen=True)
class EventCandidate:
    event_id: str
    source_id: str
    published_at: str
    issuer_name: str
    ticker: str
    event_type: str
    direction: int
    confidence: float
    surprise: float
    horizon: str
    summary: str
    evidence: tuple[str, ...]

    def validate(self) -> "EventCandidate":
        if not self.event_id.strip() or not self.source_id.strip():
            raise ValueError("event_id and source_id are required")
        try:
            dt = datetime.fromisoformat(self.published_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("published_at must be ISO-8601") from exc
        if dt.tzinfo is None:
            raise ValueError("published_at must include timezone")
        if self.event_type not in EVENT_TYPES:
            raise ValueError(f"unsupported event_type: {self.event_type}")
        if self.direction not in DIRECTIONS:
            raise ValueError("direction must be -1, 0, or 1")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be within [0, 1]")
        if not 0.0 <= self.surprise <= 1.0:
            raise ValueError("surprise must be within [0, 1]")
        if self.horizon not in HORIZONS:
            raise ValueError(f"unsupported horizon: {self.horizon}")
        if not self.summary.strip():
            raise ValueError("summary is required")
        if not self.evidence or any(not item.strip() for item in self.evidence):
            raise ValueError("at least one non-empty evidence quote is required")
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        result = asdict(self)
        result["evidence"] = list(self.evidence)
        return result
