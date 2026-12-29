"""Adapters from Project3's stored article model to the isolated intelligence core.

This layer is additive: it does not create tables, alter existing rows, or call providers.
"""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
import re
import hashlib
import json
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

# DART report-title rules are deliberately narrow. They identify the disclosed
# event class, not its price direction or economic materiality.
DART_TITLE_RULES = (
    ("capital", "자기주식", ("취득", "처분", "소각", "신탁계약")),
    ("capital", "신탁계약", ("체결", "해지", "연장", "결과")),
    ("capital", "유상증자", ()),
    ("capital", "무상증자", ()),
    ("capital", "감자", ()),
    ("capital", "전환사채", ("발행", "취득", "처분", "전환")),
    ("capital", "신주인수권부사채", ()),
    ("contract", "단일판매", ("공급계약",)),
    ("contract", "공급계약", ("체결", "해지", "정정")),
    ("management", "최대주주", ("변경",)),
    ("management", "대표이사", ("변경", "선임", "해임")),
    ("earnings", "영업실적", ("잠정", "공시")),
)
KST = timezone(timedelta(hours=9))


def _normalize_published_at(value: Any, source_type: str) -> datetime | None:
    """Normalize ISO timestamps; DART compact report dates are KST date-only."""
    raw = str(value or "").strip()
    if not raw:
        return None
    if source_type.lower() == "dart" and re.fullmatch(r"\d{8}", raw):
        try:
            return datetime.strptime(raw, "%Y%m%d").replace(tzinfo=KST)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    # Do not silently assign a timezone to an ambiguous timestamp.
    if dt.tzinfo is None:
        return None
    return dt


def _event_from_dart_title(title: str, description: str) -> tuple[str | None, str | None]:
    text = f"{title} {description}".replace(" ", "")
    for event_type, anchor, required in DART_TITLE_RULES:
        if anchor in text and (not required or any(term in text for term in required)):
            return event_type, f"DART_TITLE_RULE:{anchor}"
    return None, None


def build_event_candidate(article: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any] | None:
    """Build a conservative structured candidate; never infer direction from keywords."""
    title = str(article.get("title") or "").strip()
    description = str(article.get("description") or "").strip()
    source_type = str(article.get("source_type") or "").lower()
    published_at = _normalize_published_at(article.get("published_at"), source_type)
    if published_at is None:
        return None

    categories = analysis.get("categories") or []
    event_type = next((CATEGORY_TO_EVENT.get(x.get("category")) for x in categories
                       if isinstance(x, dict) and CATEGORY_TO_EVENT.get(x.get("category"))), None)
    detection_basis = "EXISTING_CATEGORY" if event_type else None
    if event_type is None and source_type == "dart":
        event_type, detection_basis = _event_from_dart_title(title, description)
    if not event_type:
        return None

    evidence = tuple(x for x in (title, description) if x)
    if not evidence:
        return None
    source_id = str(article.get("url") or article.get("article_id") or title).strip()
    raw = article.get("raw_json") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    issuer = str(raw.get("corp_name") or (analysis.get("matched_stocks") or [""])[0])
    ticker = str(raw.get("stock_code") or "").strip()
    ticker = ticker.upper()
    if ticker.isdigit() and len(ticker) <= 6:
        ticker = ticker.zfill(6)
    source_document = str(article.get("source_document_text") or "").strip()
    source_meta = article.get("source_document_meta") or analysis.get("source_document") or {}
    if not isinstance(source_meta, dict):
        source_meta = {}
    document_status = str(source_meta.get("status") or ("FETCHED" if source_document else "NOT_FETCHED"))
    evidence = tuple(x for x in (title, description) if x)
    if source_document:
        # Keep only bounded, source-derived excerpts; never inject the whole filing.
        for phrase in ("자기주식", "신탁계약", "해지", "취득", "처분", "소각", "계약금액", "취득예정", "처분예정"):
            match = re.search(r"[^\n.]{0,100}" + re.escape(phrase) + r"[^\n.]{0,180}", source_document)
            if match:
                excerpt = re.sub(r"\s+", " ", match.group(0)).strip()
                if excerpt and excerpt not in evidence:
                    evidence += (excerpt,)
                if len(evidence) >= 6:
                    break
    candidate = EventCandidate(
        event_id=f"p3-{article.get('article_id') or hashlib.sha256(source_id.encode('utf-8')).hexdigest()[:16]}",
        source_id=source_id, published_at=published_at.isoformat(), issuer_name=issuer,
        ticker=ticker, event_type=event_type, direction=0,
        confidence=0.0, surprise=0.0, horizon="unknown",
        summary=title or description, evidence=evidence,
    )
    result = candidate.to_dict()
    result.update({
        "direction_status": "UNASSESSED",
        "confidence_status": "NOT_CALIBRATED",
        "surprise_status": "NOT_ASSESSED",
        "factor_score": None,
        "classification_basis": detection_basis,
        "source_type": source_type or "unknown",
        "source_document": {
            "status": document_status,
            "receipt_no": str(source_meta.get("receipt_no") or raw.get("rcept_no") or "") or None,
            "evidence_scope": "OPEN_DART_ORIGINAL_XML" if source_document else "TITLE_AND_LIST_METADATA",
            "error": source_meta.get("error") if document_status == "FAILED" else None,
            "files": source_meta.get("files", []) if document_status == "FETCHED" else [],
            "truncated": bool(source_meta.get("truncated", False)) if document_status == "FETCHED" else False,
        },
        "limitations": [
            "공시 제목 규칙은 이벤트 유형 후보만 식별하며 중요도·실제 이행 여부를 판정하지 않습니다.",
            "방향성은 키워드만으로 추정하지 않았습니다.",
            "확률·서프라이즈·예상수익률은 산출 또는 보정되지 않았습니다.",
            "거래일 정렬에는 실제 거래소 세션 캘린더가 필요합니다.",
            "원문 미수집 상태에서는 제목·공시목록 메타데이터만 근거로 사용합니다.",
        ],
    })
    audit = audit_event(candidate, f"{title}\n{description}\n{source_document}")
    result["evidence_audit"] = {
        "verdict": ("VERIFIED" if source_document and not audit.issues and not audit.unsupported_quotes else ("REVIEW" if source_document else ("UNVERIFIED" if source_type == "dart" else audit.verdict))),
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
