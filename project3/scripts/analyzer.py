from __future__ import annotations
import re
from typing import Any

CATEGORY_RULES = {
    "정책·규제": ["정책", "정부", "국회", "법안", "규제", "지원", "보조금", "세액공제", "예산", "산업부", "과기부", "한한령", "문화 규제", "콘텐츠 유통 허용", "공연 허용"],
    "실적·가이던스": ["실적", "영업이익", "매출", "흑자", "적자", "가이던스", "잠정실적", "어닝"],
    "수주·공급계약": ["수주", "공급계약", "계약 체결", "납품", "발주", "LOI", "MOU"],
    "투자·증설": ["투자", "증설", "공장", "CAPEX", "생산능력", "설비투자"],
    "기술·제품": ["개발", "양산", "기술", "특허", "신제품", "상용화", "인증"],
    "공급망·수급·가격": ["공급부족", "공급 차질", "공급망", "원재료", "소재 가격", "가격 인상", "가격 상승", "수요 증가", "수급"],
    "해외·산업 이벤트": ["미국", "중국", "일본", "유럽", "글로벌", "관세"],
    "인수·지분": ["인수", "합병", "M&A", "지분", "공개매수"],
    "임상·허가": ["임상", "FDA", "식약처", "허가", "승인", "임상시험"],
}
NEGATIVE_TERMS = ["부인", "사실무근", "취소", "철회", "무산", "불허", "중단", "소송", "제재", "적자전환", "감소", "하향", "리콜"]


def clean_html(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", value).strip()



def build_search_jobs(theme_name: str, members: list[dict[str, Any]],
                      theme_terms: list[str], max_theme_terms: int = 3) -> list[tuple[str, str, str]]:
    """Build separate theme-context and selected-company news searches.

    Theme searches deliberately omit company names to find policy, diplomatic,
    and industry events. Company searches use the selected leaders' names so
    company-specific catalysts are not limited to the theme dictionary.
    """
    terms = list(dict.fromkeys(str(term).strip() for term in theme_terms
                               if isinstance(term, str) and term.strip()))
    if not terms and theme_name.strip():
        terms = [theme_name.strip()]
    jobs: list[tuple[str, str, str]] = [
        (term, "THEME", theme_name) for term in terms[:max(1, max_theme_terms)]
    ]
    seen_companies: set[str] = set()
    for member in members:
        stock_name = str(member.get("stock_name") or "").strip()
        if stock_name and stock_name not in seen_companies:
            seen_companies.add(stock_name)
            jobs.append((stock_name, "COMPANY", stock_name))
    return jobs

def classify_article(article: dict[str, Any], theme_name: str, stock_names: list[str],
                     theme_terms: list[str] | None = None,
                     search_scopes: list[str] | None = None) -> dict[str, Any]:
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
    theme_term_hits = [term for term in (theme_terms or [])
                       if term and str(term).casefold() in text]
    negative_hits = [term for term in NEGATIVE_TERMS if term.casefold() in text]
    scopes = list(dict.fromkeys(search_scopes or []))
    event_hits = [item for item in matched]
    has_event = bool(event_hits)
    has_theme_evidence = bool(theme_hit or theme_term_hits)
    has_company_evidence = bool(stock_hits)

    # Relevance is intentionally conservative: a company-name mention alone,
    # or a generic filing category alone, cannot establish theme relevance.
    if has_theme_evidence and has_event and not negative_hits:
        relevance = "HIGH"
    elif has_theme_evidence or (has_company_evidence and has_event):
        relevance = "MEDIUM"
    else:
        relevance = "LOW"

    if negative_hits and relevance == "HIGH":
        relevance = "MEDIUM"

    if relevance == "LOW":
        catalyst_scope = "UNRELATED" if has_company_evidence or has_event else "UNKNOWN"
    elif has_theme_evidence and "THEME" in scopes:
        catalyst_scope = "THEME_WIDE"
    elif has_company_evidence and has_event:
        catalyst_scope = "COMPANY_SPECIFIC"
    elif has_theme_evidence:
        catalyst_scope = "INDUSTRY_CONTEXT"
    else:
        catalyst_scope = "UNKNOWN"

    score = (3 if theme_hit else 0) + min(3, len(theme_term_hits) * 2)
    score += min(2, len(stock_hits))
    score += min(2, len(matched))
    if negative_hits:
        score = max(0, score - 2)
    return {
        "relevance": relevance, "score": score, "categories": matched,
        "matched_stocks": stock_hits, "theme_name_match": theme_hit,
        "theme_term_matches": theme_term_hits,
        "theme_term_match": bool(theme_term_hits),
        "negative_terms": negative_hits,
        "direction_hint": "NEGATIVE_TERMS_PRESENT" if negative_hits else "UNASSESSED",
        "causality_status": "UNVERIFIED",
        "catalyst_scope": catalyst_scope,
        "search_scopes": scopes,
        "reason_note": (
            "테마명·테마 키워드 및 이벤트 단서를 함께 평가한 관련성 후보입니다. "
            "기업명 단독 언급이나 일반 공시 유형만으로 테마 관련성을 높이지 않습니다. "
            "주가 반응과 시간 순서를 대조하기 전에는 인과관계를 확정하지 않습니다."
        ),
    }


def infer_theme_status(articles: list[dict[str, Any]], rising_ratio: float | None = None) -> tuple[str, str]:
    strong = [a for a in articles if a.get("relevance") == "HIGH"]
    medium = [a for a in articles if a.get("relevance") == "MEDIUM"]
    if strong:
        return "원인 후보 확인", "테마 키워드와 이벤트 단서가 함께 확인된 후보가 있습니다. 발표 시각과 주가 반응을 대조하기 전에는 원인으로 확정할 수 없습니다."
    if medium:
        return "유력 후보 존재", "관련 단서는 있으나 테마 촉매인지 기업 개별 이슈인지 추가 확인이 필요합니다."
    if articles:
        return "원인 미확인", "검색 결과는 있으나 테마 움직임을 설명할 구체적 근거가 부족합니다."
    return "원인 미확인", "저장된 검색 결과가 없습니다. 수집 전이거나 API 설정·검색 결과를 확인해야 합니다."
