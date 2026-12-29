import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from server import summarize_member_returns


def returns(*changes):
    return {str(i): {"change_pct": value} for i, value in enumerate(changes)}


class P2ThemeEvaluationTests(unittest.TestCase):
    def test_theme_wide_badge_matches_p3_breadth_rule(self):
        result = summarize_member_returns(returns(2.0, 1.5, 1.0, 0.5, 0.2), 5)
        self.assertEqual(result["member_classification_badge"], "테마")
        self.assertEqual(result["up_count"], 5)
        self.assertAlmostEqual(result["up_ratio"], 100.0)

    def test_single_badge_when_positive_move_is_concentrated(self):
        result = summarize_member_returns(returns(10.0, 1.0, 0.0, -1.0, -2.0), 5)
        self.assertEqual(result["member_classification_badge"], "단일")

    def test_individual_badge_for_one_rising_stock(self):
        result = summarize_member_returns(returns(1.0, -1.0, -2.0, -3.0), 4)
        self.assertEqual(result["member_classification_badge"], "개별")

    def test_mixed_badge_when_breadth_is_positive_but_ex_top_median_is_not(self):
        result = summarize_member_returns(returns(2.0, 1.0, 1.0, -1.5, -1.5), 5)
        self.assertEqual(result["member_classification_badge"], "혼합")

    def test_missing_returns_are_excluded_from_summary(self):
        result = summarize_member_returns(
            {"a": {"change_pct": 2.0}, "b": {"change_pct": None}, "c": {"change_pct": -1.0}},
            3,
        )
        self.assertEqual(result["return_success_count"], 2)
        self.assertEqual(result["return_missing_count"], 1)
        self.assertAlmostEqual(result["member_mean_return"], 0.5)
        self.assertEqual(result["up_ratio"], 50.0)

    def test_no_rising_stocks(self):
        result = summarize_member_returns(returns(0.0, -1.0, -2.0), 3)
        self.assertEqual(result["member_classification_badge"], "상승 없음")


if __name__ == "__main__":
    unittest.main()
