from __future__ import annotations
import re
from typing import Any

CATEGORY_RULES = {
    "정책·규제": ["정책", "정부", "국회", "법안", "규제", "지원", "보조금", "세액공제", "예산", "산업부", "과기부"],
    "실적·가이던스": ["실적", "영업이익", "매출", "흑자", "적자", "가이던스", "잠정실적", "어닝"],
    "수주·공급계약": ["수주", "공급계약", "계약 체결", "납품", "발주", "LOI", "MOU"],
    "투자·증설": ["투자", "증설", "공장", "CAPEX", "생산능력", "설비투자"],
    "기술·제품": ["개발", "양산", "기술", "특허", "신제품", "상용화", "인증"],
    "해외·산업 이벤트": ["미국", "중국", "일본", "유럽", "글로벌", "관세", "공급부족", "가격 인상", "가격 상승"],
    "인수·지분": ["인수", "합병", "M&A", "지분", "공개매수"],
    "임상·허가": ["임상", "FDA", "식약처", "허가", "승인", "임상시험"],
}
NEGATIVE_TERMS = ["부인", "취소", "철회", "소송", "제재", "적자전환", "감소", "하향", "리콜"]


def clean_html(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", value).strip()


def classify_article(
    article: dict[str, Any], theme_name: str, stock_names: list[str],
    theme_terms: list[str] | None = None,
) -> dict[str, Any]:
    title = clean_html(str(article.get("title", "")))
    desc = clean_html(str(article.get("description", "")))
    text = f"{title} {desc}".casefold()
    matched = []
    for category, terms in CATEGORY_RULES.items():
        hits = [term for term in terms if term.casefold() in text]
        if hits:
            matched.append({"category": category, "terms": hits})
    stock_hits = [name for name in stock_names if name and name.casefold() in text]
    theme_hit = bool(theme_name and theme_name.casefold() in text)
    theme_terms = theme_terms or []
    theme_keyword_hits = [term for term in theme_terms if term and term.casefold() in text]
    negative_hits = [term for term in NEGATIVE_TERMS if term.casefold() in text]
    score = (2 if theme_hit else 0) + min(3, len(stock_hits)) + min(3, len(matched))
    score += min(2, len(theme_keyword_hits))
    score += 1 if article.get("source_type") == "dart" else 0
    score -= 1 if negative_hits else 0
    relevance = "HIGH" if score >= 5 else "MEDIUM" if score >= 3 else "LOW"
    # A company-name-only hit is a discovery candidate, not evidence of theme linkage.
    if stock_hits and not (theme_hit or theme_keyword_hits):
        relevance = "MEDIUM" if relevance == "HIGH" else relevance
    return {
        "relevance": relevance, "score": score, "categories": matched,
        "matched_stocks": stock_hits, "theme_name_match": theme_hit,
        "theme_keyword_hits": theme_keyword_hits,
        "theme_relevance_basis": "THEME_TERM_MATCH" if (theme_hit or theme_keyword_hits) else "COMPANY_OR_GENERAL_KEYWORDS_ONLY",
        "negative_terms": negative_hits, "direction_hint": "NEGATIVE_TERMS_PRESENT" if negative_hits else "UNASSESSED",
        "causality_status": "UNVERIFIED",
        "reason_note": "검색어·제목·요약의 키워드 기반 후보 점수입니다. 호재·악재 방향이나 주가 상승의 인과관계를 확정하지 않습니다.",
    }


def infer_theme_status(articles: list[dict[str, Any]], rising_ratio: float | None = None) -> tuple[str, str]:
    strong = [a for a in articles if a.get("relevance") == "HIGH"]
    medium = [a for a in articles if a.get("relevance") == "MEDIUM"]
    if strong:
        return "원인 후보 확인", "관련도가 높은 뉴스·공시 후보가 검색됐습니다. 발표 시각과 주가 반응을 대조하기 전에는 원인으로 확정할 수 없습니다."
    if medium:
        return "유력 후보 존재", "일부 관련 자료가 검색됐지만 직접적인 상승 촉매인지는 확인되지 않았습니다."
    if articles:
        return "원인 미확인", "검색 결과는 있으나 테마 움직임을 설명할 구체적 근거가 부족합니다."
    return "원인 미확인", "저장된 검색 결과가 없습니다. 수집 전이거나 API 설정·검색 결과를 확인해야 합니다."
