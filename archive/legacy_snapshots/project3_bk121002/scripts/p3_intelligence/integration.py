"""Adapters from Project3's stored article model to the isolated intelligence core.

This layer is additive: it does not create tables, alter existing rows, or call providers.
"""
from __future__ import annotations
from datetime import datetime
import hashlib
from typing import Any

from .event_schema import EventCandidate
from .critic import audit_event
from .retrieval import SourceDocument, hybrid_search

CATEGORY_TO_EVENT = {
    "정책·규제": "regulation", "실적·가이던스": "earnings",
    "수주·공급계약": "contract", "투자·증설": "capital",
    "기술·제품": "product", "공급망·수급·가격": "supply_chain",
    "해외·산업 이벤트": "macro", "인수·지분": "capital",
    "임상·허가": "regulation",
}


def build_event_candidate(article: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any] | None:
    """Build a conservative structured candidate; never infer direction from keywords."""
    categories = analysis.get("categories") or []
    event_type = next((CATEGORY_TO_EVENT.get(x.get("category")) for x in categories
                       if isinstance(x, dict) and CATEGORY_TO_EVENT.get(x.get("category"))), None)
    published_at = article.get("published_at")
    if not event_type or not published_at:
        return None
    try:
        dt = datetime.fromisoformat(str(published_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    title = str(article.get("title") or "").strip()
    description = str(article.get("description") or "").strip()
    evidence = tuple(x for x in (title, description) if x)
    if not evidence:
        return None
    source_id = str(article.get("url") or article.get("article_id") or title).strip()
    issuer = str((analysis.get("matched_stocks") or [""])[0])
    candidate = EventCandidate(
        event_id=f"p3-{article.get('article_id') or hashlib.sha256(source_id.encode('utf-8')).hexdigest()[:16]}",
        source_id=source_id, published_at=dt.isoformat(), issuer_name=issuer,
        ticker="", event_type=event_type, direction=0,
        confidence=0.0, surprise=0.0, horizon="unknown",
        summary=title or description, evidence=evidence,
    )
    result = candidate.to_dict()
    result.update({
        "direction_status": "UNASSESSED",
        "confidence_status": "NOT_CALIBRATED",
        "surprise_status": "NOT_ASSESSED",
        "factor_score": None,
        "limitations": [
            "방향성은 키워드만으로 추정하지 않았습니다.",
            "확률·서프라이즈·예상수익률은 산출 또는 보정되지 않았습니다.",
            "거래일 정렬에는 실제 거래소 세션 캘린더가 필요합니다.",
        ],
    })
    audit = audit_event(candidate, f"{title}\n{description}")
    result["evidence_audit"] = {
        "verdict": audit.verdict,
        "supported_quotes": list(audit.supported_quotes),
        "unsupported_quotes": list(audit.unsupported_quotes),
        "issues": list(audit.issues),
    }
    return result


def related_documents(article: dict[str, Any], articles: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    """BM25 lexical retrieval for contextual reading, not causal evidence."""
    docs = []
    by_id = {}
    for row in articles:
        doc_id = str(row.get("article_id") or "")
        if not doc_id or doc_id == str(article.get("article_id") or ""):
            continue
        doc = SourceDocument(doc_id, str(row.get("title") or ""),
                             str(row.get("description") or ""),
                             str(row.get("published_at") or ""),
                             str(row.get("source_type") or ""))
        docs.append(doc)
        by_id[doc_id] = row
    query = f"{article.get('title') or ''} {article.get('description') or ''}"
    ranked = hybrid_search(query, docs, limit=limit)
    return [{"article_id": doc_id, "title": by_id[doc_id].get("title"),
             "published_at": by_id[doc_id].get("published_at"),
             "url": by_id[doc_id].get("url"), "retrieval_score": round(score, 6)}
            for doc_id, score in ranked]
