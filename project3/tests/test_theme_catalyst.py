import unittest
from datetime import date
from scripts.theme_catalyst import analyze_theme_movement, compare_company_news, is_today_kst


class ThemeMovementTests(unittest.TestCase):
    def test_single_stock_led_selects_only_top_company(self):
        members = [
            {"stock_code": "000001", "stock_name": "A사", "daily_change_pct": "+18.50"},
            {"stock_code": "000002", "stock_name": "B사", "daily_change_pct": "+1.20"},
            {"stock_code": "000003", "stock_name": "C사", "daily_change_pct": "-0.80"},
            {"stock_code": "000004", "stock_name": "D사", "daily_change_pct": "-0.30"},
            {"stock_code": "000005", "stock_name": "E사", "daily_change_pct": "-0.40"},
            {"stock_code": "000006", "stock_name": "F사", "daily_change_pct": "-0.70"},
        ]
        result = analyze_theme_movement(members)
        self.assertEqual(result["classification"], "SINGLE_STOCK_LED")
        self.assertEqual([x["stock_name"] for x in result["selected_members"]], ["A사"])

    def test_broad_rise_selects_top_three_positive_stocks(self):
        members = [
            {"stock_name": "A사", "daily_change_pct": 12.5},
            {"stock_name": "B사", "daily_change_pct": 9.8},
            {"stock_name": "C사", "daily_change_pct": 8.2},
            {"stock_name": "D사", "daily_change_pct": 6.4},
            {"stock_name": "E사", "daily_change_pct": 4.7},
            {"stock_name": "F사", "daily_change_pct": -0.3},
        ]
        result = analyze_theme_movement(members)
        self.assertEqual(result["classification"], "THEME_WIDE")
        self.assertEqual([x["stock_name"] for x in result["selected_members"]], ["A사", "B사", "C사"])


    def test_paper_theme_example_is_single_stock_led_by_concentration(self):
        members = [
            {"stock_name": "깨끗한나라", "daily_change_pct": 28.16},
            {"stock_name": "무림페이퍼", "daily_change_pct": 1.00},
            {"stock_name": "신풍", "daily_change_pct": -0.52},
            {"stock_name": "에스엠벡셀", "daily_change_pct": -0.15},
            {"stock_name": "페이퍼코리아", "daily_change_pct": 2.40},
            {"stock_name": "한솔홀딩스", "daily_change_pct": 4.93},
        ]
        result = analyze_theme_movement(members)
        self.assertEqual(result["classification"], "SINGLE_STOCK_LED")
        self.assertEqual(result["classification_label"], "단일 종목 주도 상승")
        self.assertEqual(result["selected_members"][0]["stock_name"], "깨끗한나라")
        self.assertGreater(result["top1_positive_share"], 0.77)
        self.assertEqual(result["concentration_status"], "HIGH")
        self.assertAlmostEqual(result["top1_positive_share"], 0.7717, places=3)
        self.assertAlmostEqual(result["positive_return_gini"], 0.5756, places=3)
        self.assertEqual(result["top1_stock_name"], "깨끗한나라")
        self.assertFalse(result["decision_checks"]["theme_wide_conditions_met"])
        self.assertTrue(result["decision_checks"]["top1_share_high"])

    def test_evenly_distributed_breadth_is_theme_wide(self):
        result = analyze_theme_movement([
            {"stock_name": f"{i}사", "daily_change_pct": v}
            for i, v in enumerate([5.0, 4.5, 4.0, 3.5, 3.0, -0.2])
        ])
        self.assertEqual(result["classification"], "THEME_WIDE")
        self.assertEqual(result["concentration_status"], "LOW")

    def test_top1_exclusion_prevents_false_broad_classification(self):
        result = analyze_theme_movement([
            {"stock_name": f"{i}사", "daily_change_pct": v}
            for i, v in enumerate([20.0, 0.1, 0.2, 0.3, -0.1, -0.2])
        ])
        self.assertEqual(result["classification"], "SINGLE_STOCK_LED")
        self.assertLess(result["ex_top1_median_change_pct"], 0.3)

    def test_one_positive_stock_is_individual_not_theme_move(self):
        result = analyze_theme_movement([
            {"stock_name": "A사", "daily_change_pct": 18.0},
            {"stock_name": "B사", "daily_change_pct": -1.0},
            {"stock_name": "C사", "daily_change_pct": -0.5},
            {"stock_name": "D사", "daily_change_pct": -0.2},
        ])
        self.assertEqual(result["classification"], "INDIVIDUAL_STOCK_LED")
        self.assertEqual(result["classification_badge"], "개별")
        self.assertFalse(result["news_analysis_recommended"])
        self.assertEqual(result["selected_members"][0]["stock_name"], "A사")

    def test_multiple_risers_with_concentrated_leader_are_single_badge(self):
        result = analyze_theme_movement([
            {"stock_name": "A사", "daily_change_pct": 25.0},
            {"stock_name": "B사", "daily_change_pct": 0.8},
            {"stock_name": "C사", "daily_change_pct": 0.3},
            {"stock_name": "D사", "daily_change_pct": -2.0},
            {"stock_name": "E사", "daily_change_pct": -3.0},
        ])
        self.assertEqual(result["classification"], "SINGLE_STOCK_LED")
        self.assertEqual(result["classification_badge"], "단일")
        self.assertFalse(result["news_analysis_recommended"])

    def test_no_positive_stocks_skips_news(self):
        result = analyze_theme_movement([
            {"stock_name": "A", "daily_change_pct": -1},
            {"stock_name": "B", "daily_change_pct": 0},
        ])
        self.assertEqual(result["classification"], "NO_BROAD_RISE")
        self.assertEqual(result["selected_members"], [])

    def test_missing_change_values_are_not_guessed(self):
        result = analyze_theme_movement([{"stock_name": "A", "daily_change_pct": None}])
        self.assertEqual(result["classification"], "판정 불가")
        self.assertEqual(result["status"], "DATA_UNAVAILABLE")


class NewsComparisonTests(unittest.TestCase):
    def test_shared_business_driver_across_companies(self):
        result = compare_company_news({
            "A사": [{"title": "정부의 주택 공급 확대 정책 발표", "description": "아파트 공급 확대"}],
            "B사": [{"title": "주택 공급 확대 정책에 따른 가구 수요 기대", "description": "신규 아파트 공급"}],
            "C사": [{"title": "신제품 출시", "description": "신규 가구 제품"}],
        }, "가구")
        self.assertEqual(result["verdict"], "SHARED_THEME_DRIVER_CANDIDATE")
        self.assertIn("주택 공급·입주 회복", [x["driver"] for x in result["shared_drivers"]])

    def test_no_common_driver_remains_company_specific_or_unclear(self):
        result = compare_company_news({
            "A사": [{"title": "영업이익 증가로 실적 개선", "description": "수익성 개선"}],
            "B사": [{"title": "자사주 취득 결정", "description": "주주가치 제고"}],
            "C사": [{"title": "신제품 출시", "description": "기술 개발 완료"}],
        }, "가구")
        self.assertEqual(result["verdict"], "COMPANY_SPECIFIC_OR_UNCLEAR")

    def test_semantic_aliases_link_different_headline_wording(self):
        result = compare_company_news({
            "A사": [{"title": "정부, 신규 주택 공급 확대 방안 발표", "description": "공공주택 공급 확대"}],
            "B사": [{"title": "아파트 입주 물량 증가로 가구 수요 개선 기대", "description": "신규 아파트 입주 증가 전망"}],
            "C사": [{"title": "주택시장 회복에 인테리어 수요 증가 전망", "description": "리모델링 수요 확대"}],
        }, "가구")
        drivers = [item["driver"] for item in result["shared_drivers"]]
        self.assertIn("주택 공급·입주 회복", drivers)
        self.assertIn("가구·인테리어 수요 회복", drivers)
        self.assertEqual(result["method"], "LOCAL_SEMANTIC_DRIVER_ONTOLOGY_V2")
        self.assertGreaterEqual(result["shared_drivers"][0]["evidence_score"], 0.8)

    def test_shared_driver_requires_two_distinct_companies(self):
        result = compare_company_news({
            "A사": [{"title": "대규모 수주 계약 체결", "description": "장기 공급 계약"}],
            "B사": [{"title": "자사주 취득 결정", "description": "주주가치 제고"}],
            "C사": [{"title": "신제품 출시", "description": "신규 제품 공개"}],
        }, "산업재")
        self.assertEqual(result["verdict"], "COMPANY_SPECIFIC_OR_UNCLEAR")
        self.assertEqual(result["shared_drivers"], [])

    def test_evidence_score_is_not_reported_as_probability(self):
        result = compare_company_news({
            "A사": [{"title": "원자재 가격 하락으로 원가 부담 완화", "description": "목재 가격 하락"}],
            "B사": [{"title": "원재료 비용 감소로 수익성 개선", "description": "원가율 개선 기대"}],
        }, "가구")
        candidate = next(x for x in result["shared_drivers"] if x["driver"] == "원자재·원가 부담 완화")
        self.assertIn(candidate["evidence_level"], {"HIGH", "MEDIUM", "LOW"})
        self.assertIn("확률이 아니라", " ".join(result["limitations"]))

    def test_today_filter_uses_kst_date(self):
        target = date(2026, 12, 11)
        self.assertTrue(is_today_kst("Fri, 11 Dec 2026 00:30:00 +0900", target))
        self.assertFalse(is_today_kst("Thu, 10 Dec 2026 23:59:00 +0900", target))
        self.assertTrue(is_today_kst("20261211", target))
        self.assertFalse(is_today_kst("20261210", target))


if __name__ == "__main__":
    unittest.main()
