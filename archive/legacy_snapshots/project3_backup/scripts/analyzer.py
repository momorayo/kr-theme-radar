from __future__ import annotations
import re
from datetime import datetime, timezone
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

def classify_article(article: dict[str, Any], theme_name: str, stock_names: list[str]) -> dict[str, Any]:
    title = clean_html(str(article.get("title", "")))
    desc = clean_html(str(article.get("description", "")))
    text = f"{title} {desc}".lower()
    matched = []
    for category, terms in CATEGORY_RULES.items():
        hits = [term for term in terms if term.lower() in text]
        if hits:
            matched.append({"category": category, "terms": hits})
    stock_hits = [name for name in stock_names if name and name.lower() in text]
    theme_hit = theme_name.lower() in text if theme_name else False
    negative_hits = [term for term in NEGATIVE_TERMS if term.lower() in text]
    score = 0
    score += 2 if theme_hit else 0
    score += min(3, len(stock_hits))
    score += min(3, len(matched))
    score += 1 if article.get("source_type") == "dart" else 0
    score -= 1 if negative_hits else 0

    # This is a relevance/catalyst candidate score, never proof of causality.
    if score >= 5:
        relevance = "HIGH"
    elif score >= 3:
        relevance = "MEDIUM"
    else:
        relevance = "LOW"

    return {
        "relevance": relevance,
        "score": score,
        "categories": matched,
        "matched_stocks": stock_hits,
        "theme_name_match": theme_hit,
        "negative_terms": negative_hits,
        "causality_status": "UNVERIFIED",
        "reason_note": "검색어·본문 키워드 기반 후보 점수입니다. 주가 상승의 인과관계를 확정하지 않습니다.",
    }

def infer_theme_status(articles: list[dict[str, Any]], rising_ratio: float | None = None) -> tuple[str, str]:
    strong = [a for a in articles if a.get("relevance") == "HIGH"]
    medium = [a for a in articles if a.get("relevance") == "MEDIUM"]
    if strong:
        return "원인 후보 확인", "관련성이 높은 뉴스 후보가 검색됐습니다. 발표 시각과 주가 반응을 추가 대조해야 합니다."
    if medium:
        return "유력 후보 존재", "일부 관련 뉴스가 검색됐지만 직접적인 상승 촉매인지는 확인되지 않았습니다."
    if articles:
        return "원인 미확인", "검색 결과는 있으나 테마 상승을 설명할 만큼 구체적인 근거가 부족합니다."
    return "원인 미확인", "검색 결과가 없거나 뉴스 수집이 수행되지 않았습니다."
