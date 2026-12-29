"""Transparent research factor; not a return prediction."""
from .event_schema import EventCandidate

HORIZON_WEIGHT = {
    "intraday": 1.00, "short": 0.90, "medium": 0.70,
    "long": 0.50, "unknown": 0.40,
}

def event_factor(event: EventCandidate) -> float:
    event.validate()
    raw = event.direction * event.confidence * (0.5 + 0.5 * event.surprise) * HORIZON_WEIGHT[event.horizon]
    return max(-1.0, min(1.0, raw))
