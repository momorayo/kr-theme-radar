"""Evidence-grounding checks. This is not a truth-verification model."""
from dataclasses import dataclass
from .event_schema import EventCandidate

@dataclass(frozen=True)
class CriticResult:
    verdict: str
    confidence: float
    supported_quotes: tuple[str, ...]
    unsupported_quotes: tuple[str, ...]
    issues: tuple[str, ...]

def audit_event(event: EventCandidate, source_text: str) -> CriticResult:
    event.validate()
    supported, unsupported = [], []
    normalized_source = " ".join(source_text.split())
    for quote in event.evidence:
        normalized_quote = " ".join(quote.split())
        if normalized_quote and normalized_quote in normalized_source:
            supported.append(quote)
        else:
            unsupported.append(quote)
    issues = []
    if unsupported:
        issues.append("일부 인용 근거가 제공된 원문에서 정확히 확인되지 않음")
    if not event.ticker.strip():
        issues.append("종목 코드 미확인")
    if not event.issuer_name.strip():
        issues.append("발행사/대상 기업 미확인")
    if unsupported:
        verdict, confidence = "REVISE", 0.25
    elif issues:
        verdict, confidence = "REVIEW", 0.65
    else:
        verdict, confidence = "EVIDENCE_MATCHED", 0.90
    return CriticResult(verdict, confidence, tuple(supported), tuple(unsupported), tuple(issues))
