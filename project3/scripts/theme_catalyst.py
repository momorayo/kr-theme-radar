from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

KST = timezone(timedelta(hours=9))

# Transparent, editable first-pass signal dictionary. These are comparison clues,
# not proof of causality. Similar wording is grouped under the same business driver.
# Semantic driver concepts. Different newsroom expressions are normalized to the
# same underlying business driver. This is a transparent local ontology, not an
# external LLM; every match returns the phrases that triggered it.
DRIVER_CONCEPTS: dict[str, dict[str, Any]] = {
    "주택 공급·입주 회복": {
        "phrases": ("주택 공급 확대", "주택 공급 증가", "신규 주택 공급", "공공주택 공급",
                    "아파트 공급", "입주 물량 증가", "입주 물량 확대", "신규 아파트 입주",
                    "주택 착공 증가", "분양 물량 증가", "주택시장 회복", "주택 경기 회복",
                    "주택경기 회복", "주택 시장 회복", "아파트 입주 증가"),
        "specificity": 0.95,
    },
    "건설·재건축 경기": {
        "phrases": ("건설 경기 회복", "건설경기 회복", "건설 수주 증가", "건설 투자 확대",
                    "재건축 규제 완화", "재개발 사업 확대", "정비사업 활성화", "건설 경기 개선"),
        "specificity": 0.9,
    },
    "가구·인테리어 수요 회복": {
        "phrases": ("가구 수요 증가", "가구 수요 회복", "가구 수요 개선", "가구 판매 증가", "가구 소비 회복",
                    "인테리어 수요 증가", "인테리어 수요 개선", "리모델링 수요 증가", "리모델링 수요 확대",
                    "홈퍼니싱 수요", "혼수 수요 증가"),
        "specificity": 0.95,
    },
    "원자재·원가 부담 완화": {
        "phrases": ("원자재 가격 하락", "원재료 가격 하락", "목재 가격 하락", "원가 부담 완화",
                    "원가율 개선", "투입 비용 감소", "원재료 비용 감소", "원자재 수급 안정"),
        "specificity": 0.9,
    },
    "정부 정책·규제 변화": {
        "phrases": ("정부 정책", "정책 수혜", "규제 완화", "규제 해제", "지원책 발표",
                    "보조금 지원", "세액공제 확대", "정부 지원 확대", "국책 과제 선정"),
        "specificity": 0.75,
    },
    "금리·금융 환경 변화": {
        "phrases": ("금리 인하", "금리 하락", "기준금리 인하", "대출 금리 하락",
                    "금융 여건 개선", "금융 완화", "채권 금리 하락"),
        "specificity": 0.8,
    },
    "소비·내수 회복": {
        "phrases": ("소비 회복", "내수 회복", "소비 심리 개선", "소비 지출 증가",
                    "소매 판매 증가", "민간 소비 개선", "소비 시장 회복"),
        "specificity": 0.8,
    },
    "수출·해외 시장 확대": {
        "phrases": ("수출 증가", "수출 확대", "해외 수주", "해외 시장 진출", "미국 시장 확대",
                    "중국 시장 진출", "유럽 시장 진출", "관세 인하 수혜"),
        "specificity": 0.8,
    },
    "산업 공급망 변화": {
        "phrases": ("공급 부족", "공급 차질", "공급망 재편", "생산 차질", "반도체 공급 감소",
                    "재고 감소", "재고 부족", "납기 지연"),
        "specificity": 0.75,
    },
    "기술·제품 상용화": {
        "phrases": ("신기술 개발", "기술 개발 완료", "기술 이전", "신제품 출시", "제품 출시",
                    "양산 돌입", "양산 시작", "상용화 성공", "상용화 임박"),
        "specificity": 0.7,
    },
    "수주·공급 계약": {
        "phrases": ("대규모 수주", "공급 계약 체결", "납품 계약 체결", "수주 확대",
                    "장기 공급 계약", "단일판매 공급계약"),
        "specificity": 0.85,
    },
}

# Backward-compatible name used by a few older tests/integrations.
SIGNAL_GROUPS = {name: data["phrases"] for name, data in DRIVER_CONCEPTS.items()}



def parse_number(value: Any) -> float | None:
    if value is None:
        return None
    raw = str(value).strip().replace(",", "").replace("%", "")
    if not raw or raw in {"-", "--", "N/A", "None"}:
        return None
    # Provider daily change values preserve their explicit sign.
    raw = raw.replace("−", "-")
    try:
        return float(raw)
    except ValueError:
        return None


def kst_today() -> date:
    return datetime.now(KST).date()


def is_today_kst(value: Any, today: date | None = None) -> bool:
    """True only for a parseable timestamp whose calendar date is today in KST."""
    target = today or kst_today()
    raw = str(value or "").strip()
    if not raw:
        return False
    # OpenDART list dates are YYYYMMDD and represent the KST filing date.
    if re.fullmatch(r"\d{8}", raw):
        try:
            return datetime.strptime(raw, "%Y%m%d").date() == target
        except ValueError:
            return False
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            return False
    if dt.tzinfo is None:
        return False
    return dt.astimezone(KST).date() == target


def _gini_coefficient(values: list[float]) -> float | None:
    """Gini inequality of non-negative positive-return magnitudes."""
    clean = sorted(max(0.0, float(v)) for v in values)
    if not clean or sum(clean) <= 0:
        return None
    n = len(clean)
    weighted = sum((i + 1) * value for i, value in enumerate(clean))
    return max(0.0, min(1.0, (2.0 * weighted / (n * sum(clean))) - ((n + 1) / n)))


def analyze_theme_movement(members: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify a theme move using breadth and concentration, not breadth alone.

    Concentration metrics are based on positive percentage-change magnitudes,
    not market-cap-weighted contribution (which P1 data does not currently provide).
    """
    normalized = []
    for member in members:
        row = dict(member)
        change = parse_number(row.get("daily_change_pct", row.get("flu_rt")))
        if change is None:
            continue
        row["daily_change_pct"] = change
        normalized.append(row)

    if not normalized:
        return {
            "status": "DATA_UNAVAILABLE", "classification": "판정 불가",
            "classification_label": "판정 불가", "classification_badge": "미판정",
            "news_analysis_recommended": False, "member_count": len(members),
            "valid_count": 0, "rising_count": 0, "rising_ratio": None,
            "median_change_pct": None, "mean_change_pct": None,
            "positive_mean_change_pct": None, "top1_stock_name": None,
            "top1_change_pct": None, "top1_positive_share": None,
            "positive_return_gini": None, "ex_top1_median_change_pct": None,
            "concentration_status": "NOT_APPLICABLE",
            "decision_checks": {},
            "selected_members": [], "members": [],
            "reason": "구성 종목의 당일 등락률 데이터가 없습니다.",
        }

    rising = [m for m in normalized if m["daily_change_pct"] > 0]
    ordered = sorted(normalized, key=lambda x: x["daily_change_pct"], reverse=True)
    positive_changes = [m["daily_change_pct"] for m in rising]
    positive_sum = sum(positive_changes)
    top1 = ordered[0] if ordered else None
    top1_share = (top1["daily_change_pct"] / positive_sum
                  if top1 and top1["daily_change_pct"] > 0 and positive_sum > 0 else None)
    gini = _gini_coefficient(positive_changes)
    changes = sorted(m["daily_change_pct"] for m in normalized)
    mean_change = sum(changes) / len(changes)
    positive_mean = positive_sum / len(positive_changes) if positive_changes else None
    mid = len(changes) // 2
    median = changes[mid] if len(changes) % 2 else (changes[mid - 1] + changes[mid]) / 2

    without_top = ordered[1:]
    residual_changes = sorted(m["daily_change_pct"] for m in without_top)
    if residual_changes:
        rmid = len(residual_changes) // 2
        ex_top1_median = (residual_changes[rmid] if len(residual_changes) % 2
                          else (residual_changes[rmid - 1] + residual_changes[rmid]) / 2)
    else:
        ex_top1_median = None

    positive_ratio = len(rising) / len(normalized)
    breadth_ok = len(rising) > len(normalized) / 2 and median > 0
    # A single name dominates the positive move if it contributes >=60% of
    # all positive percentage-point gains, or the positive-return Gini is >=0.55.
    # These are transparent initial thresholds to calibrate against real sessions.
    top1_share_high = top1_share is not None and top1_share >= 0.60
    gini_high = gini is not None and gini >= 0.55
    concentration_high = bool(top1_share_high or gini_high)

    if not rising:
        classification = "NO_BROAD_RISE"
        selected = []
        label = "테마 상승 확인 안 됨"
        reason = "구성 종목의 당일 등락률에서 상승 종목이 확인되지 않았습니다."
    elif concentration_high and len(rising) > 1:
        classification = "SINGLE_STOCK_LED"
        selected = ordered[:1]
        label = "단일 종목 주도 상승"
        reason = (f"상승 종목은 {len(rising)}/{len(normalized)}개지만, 1위 종목의 상승률 비중이 "
                  f"{top1_share * 100:.1f}%" if top1_share is not None else "상승이 소수 종목에 집중됐습니다.")
        reason += ". 여러 종목이 상승했지만 한 종목이 상승을 주도해 테마 뉴스 분석을 생략합니다."
    elif len(rising) == 1:
        classification = "INDIVIDUAL_STOCK_LED"
        selected = ordered[:1]
        label = "개별 종목 상승"
        reason = (f"상승 종목이 {len(normalized)}개 중 {rising[0].get('stock_name', '한 종목')} 1개뿐입니다. "
                  "테마 동반 상승이 아니므로 테마 뉴스 분석을 생략합니다.")
    elif breadth_ok and ex_top1_median is not None and ex_top1_median > 0:
        classification = "THEME_WIDE"
        selected = [m for m in ordered if m["daily_change_pct"] > 0][:3]
        label = "테마 전반 상승"
        reason = (f"구성 종목 {len(normalized)}개 중 {len(rising)}개 상승, 중앙값 {median:+.2f}%이며 "
                  f"1위 종목 제외 후 중앙값도 {ex_top1_median:+.2f}%로 양수입니다. "
                  "상승이 여러 종목에 분산됐습니다.")
    elif breadth_ok:
        classification = "MIXED"
        selected = [m for m in ordered if m["daily_change_pct"] > 0][:3]
        label = "혼합형 상승"
        reason = (f"상승 종목은 과반이지만 1위 종목 제외 후 중앙값이 "
                  f"{ex_top1_median:+.2f}%로, 테마 전반 상승으로 단정하기 어렵습니다. "
                  "뚜렷한 공통 상승 구조가 아니므로 테마 뉴스 분석은 생략합니다.")
    else:
        classification = "INDIVIDUAL_STOCK_LED"
        selected = ordered[:1]
        label = "개별 종목 상승"
        reason = (f"상승 종목이 {len(rising)}/{len(normalized)}개로 과반에 미달합니다. "
                  f"{ordered[0].get('stock_name', '상위 종목')} 등 일부 종목의 개별 움직임으로 보고 "
                  "테마 뉴스 분석을 생략합니다.")

    return {
        "status": "ANALYZED", "classification": classification,
        "classification_label": label,
        "classification_badge": ("테마" if classification == "THEME_WIDE" else
                                  "단일" if classification == "SINGLE_STOCK_LED" else
                                  "개별" if classification == "INDIVIDUAL_STOCK_LED" else
                                  "혼합" if classification == "MIXED" else "상승 없음"),
        "news_analysis_recommended": classification == "THEME_WIDE",
        "member_count": len(members),
        "valid_count": len(normalized), "rising_count": len(rising),
        "rising_ratio": round(positive_ratio, 4),
        "median_change_pct": round(median, 4),
        "mean_change_pct": round(mean_change, 4),
        "positive_mean_change_pct": round(positive_mean, 4) if positive_mean is not None else None,
        "top1_stock_name": top1.get("stock_name") if top1 else None,
        "top1_change_pct": round(top1["daily_change_pct"], 4) if top1 else None,
        "top1_positive_share": round(top1_share, 4) if top1_share is not None else None,
        "positive_return_gini": round(gini, 4) if gini is not None else None,
        "ex_top1_median_change_pct": round(ex_top1_median, 4) if ex_top1_median is not None else None,
        "concentration_status": "HIGH" if concentration_high else ("LOW" if rising else "NOT_APPLICABLE"),
        "decision_checks": {
            "majority_rising": bool(breadth_ok),
            "top1_share_high": bool(top1_share_high),
            "top1_share_threshold": 0.60,
            "positive_return_gini_high": bool(gini_high),
            "positive_return_gini_threshold": 0.55,
            "concentration_high": bool(concentration_high),
            "ex_top1_median_positive": bool(ex_top1_median is not None and ex_top1_median > 0),
            "theme_wide_conditions_met": bool(breadth_ok and not concentration_high and ex_top1_median is not None and ex_top1_median > 0),
        },
        "selected_members": [{
            "stock_code": m.get("stock_code"), "stock_name": m.get("stock_name"),
            "daily_change_pct": m["daily_change_pct"],
        } for m in selected],
        "members": [{
            "stock_code": m.get("stock_code"), "stock_name": m.get("stock_name"),
            "daily_change_pct": m["daily_change_pct"],
        } for m in ordered],
        "reason": reason,
        "metric_note": "집중도는 양(+)의 종목별 등락률 크기 기준이며 시가총액 가중 실제 테마 기여도와는 다릅니다.",
    }


def _normalize_news_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    text = re.sub(r"[^0-9A-Za-z가-힣%+., ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _signal_groups(text: str) -> list[str]:
    normalized = _normalize_news_text(text)
    return [group for group, data in DRIVER_CONCEPTS.items()
            if any(_normalize_news_text(phrase) in normalized for phrase in data["phrases"])]


def _matched_phrases(text: str, driver: str) -> list[str]:
    normalized = _normalize_news_text(text)
    return [phrase for phrase in DRIVER_CONCEPTS[driver]["phrases"]
            if _normalize_news_text(phrase) in normalized]


def compare_company_news(news_by_company: dict[str, list[dict[str, Any]]],
                         theme_name: str) -> dict[str, Any]:
    """Compare same-day company news through a transparent semantic-driver ontology.

    The ontology maps editorially different but conceptually related phrases to a
    shared business driver. It deliberately requires evidence from >=2 companies.
    It is not a generative LLM and does not claim causal proof.
    """
    per_company: dict[str, dict[str, Any]] = {}
    group_companies: dict[str, set[str]] = defaultdict(set)
    group_articles: dict[str, list[dict[str, Any]]] = defaultdict(list)
    searched_companies = [name for name, rows in news_by_company.items() if rows]

    for company, articles in news_by_company.items():
        tagged = []
        company_groups: set[str] = set()
        for article in articles:
            title = str(article.get("title", ""))
            description = str(article.get("description", ""))
            text = f"{title} {description}"
            groups = _signal_groups(text)
            matched = {}
            for group in groups:
                phrases = _matched_phrases(text, group)
                matched[group] = phrases
                company_groups.add(group)
                group_companies[group].add(company)
                group_articles[group].append({
                    "company": company, "title": title,
                    "url": article.get("url", ""),
                    "published_at": article.get("published_at"),
                    "matched_phrases": phrases,
                })
            tagged.append({
                "title": title, "description": description,
                "url": article.get("url", ""),
                "published_at": article.get("published_at"),
                "signal_groups": groups, "matched_evidence": matched,
            })
        per_company[company] = {
            "article_count": len(articles), "matched_drivers": sorted(company_groups),
            "articles": tagged,
        }

    shared = []
    company_denominator = max(1, len(searched_companies))
    for driver, companies in group_companies.items():
        if len(companies) < 2:
            continue
        specificity = float(DRIVER_CONCEPTS[driver]["specificity"])
        coverage = len(companies) / company_denominator
        # Confidence is an evidence-strength indicator, not a probability.
        score = min(0.99, 0.55 * coverage + 0.45 * specificity)
        shared.append({
            "driver": driver, "companies": sorted(companies),
            "company_count": len(companies), "coverage": round(coverage, 4),
            "specificity": round(specificity, 4),
            "evidence_score": round(score, 4),
            "evidence_level": "HIGH" if score >= 0.8 else ("MEDIUM" if score >= 0.65 else "LOW"),
            "articles": group_articles[driver],
        })
    shared.sort(key=lambda x: (-x["evidence_score"], -x["company_count"],
                               -len(x["articles"]), x["driver"]))

    if shared:
        best = shared[0]
        verdict = "SHARED_THEME_DRIVER_CANDIDATE"
        label = "테마 공통 원인 후보"
        explanation = (
            f"서로 다른 {best['company_count']}개 기업의 당일 기사에서 "
            f"'{best['driver']}'라는 공통 사업 동인이 확인됐습니다. "
            f"검색 기업 대비 근거 범위는 {best['coverage'] * 100:.0f}%이며, "
            "이는 상승 원인 후보이지 인과관계 확정은 아닙니다."
        )
    elif any(per_company.values()):
        verdict = "COMPANY_SPECIFIC_OR_UNCLEAR"
        label = "개별 기업 이슈 또는 공통 원인 미확인"
        explanation = (
            "선정 기업들의 당일 기사에서 서로 다른 기업에 공통으로 나타나는 "
            "사업 동인이 확인되지 않았습니다. 개별 기업 이슈일 수 있으며, "
            "표현 사전에 없는 의미상 공통점은 놓칠 수 있습니다."
        )
    else:
        verdict = "NO_SAME_DAY_NEWS"
        label = "당일 관련 뉴스 없음"
        explanation = "선정 기업의 당일 뉴스가 검색되지 않았습니다."

    return {
        "theme_name": theme_name, "verdict": verdict, "label": label,
        "explanation": explanation, "shared_drivers": shared,
        "companies": per_company,
        "method": "LOCAL_SEMANTIC_DRIVER_ONTOLOGY_V2",
        "searched_company_count": len(news_by_company),
        "companies_with_news": len(searched_companies),
        "limitations": [
            "서로 다른 기사 표현을 사전 정의된 의미 동인으로 정규화하는 로컬 분석입니다. 외부 LLM이나 임베딩 모델을 호출하지 않습니다.",
            "evidence_score는 확률이 아니라 기업 간 근거 범위와 동인 구체성을 합친 상대 점수입니다.",
            "공통 사업 동인이 발견되어도 주가 상승의 인과관계를 자동 확정하지 않습니다.",
            "사전에 없는 표현이나 간접적 의미 관계는 놓칠 수 있으므로 실제 사례를 통해 동인 사전을 보완해야 합니다.",
        ],
    }

