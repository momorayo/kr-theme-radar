import unittest
from datetime import datetime, timedelta, timezone

from quote_freshness import quote_timestamp_diagnostic, summarize_quote_freshness


class QuoteFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.collected = datetime(2026, 12, 17, 10, 0, tzinfo=timezone(timedelta(hours=9)))

    def test_iso_timestamp_age_is_measured(self):
        result = quote_timestamp_diagnostic("2026-12-17T09:59:30+09:00", self.collected)
        self.assertEqual(result, {"timestamp_status": "valid", "timestamp_age_seconds": 30.0})

    def test_missing_and_invalid_timestamps_are_distinguished(self):
        self.assertEqual(
            quote_timestamp_diagnostic(None, self.collected),
            {"timestamp_status": "missing", "timestamp_age_seconds": None},
        )
        self.assertEqual(
            quote_timestamp_diagnostic("not-a-time", self.collected),
            {"timestamp_status": "invalid", "timestamp_age_seconds": None},
        )

    def test_old_last_trade_is_measured_not_dropped(self):
        result = quote_timestamp_diagnostic("2026-12-17T09:00:00+09:00", self.collected)
        self.assertEqual(result["timestamp_status"], "valid")
        self.assertEqual(result["timestamp_age_seconds"], 3600.0)

    def test_future_timestamp_is_flagged(self):
        result = quote_timestamp_diagnostic("2026-12-17T10:02:00+09:00", self.collected)
        self.assertEqual(result["timestamp_status"], "future")
        self.assertEqual(result["timestamp_age_seconds"], -120.0)

    def test_summary_reports_coverage_and_age_distribution(self):
        quotes = {
            "000001": {"timestamp_status": "valid", "timestamp_age_seconds": 10.0},
            "000002": {"timestamp_status": "valid", "timestamp_age_seconds": 30.0},
            "000003": {"timestamp_status": "missing", "timestamp_age_seconds": None},
            "000004": {"timestamp_status": "invalid", "timestamp_age_seconds": None},
        }
        result = summarize_quote_freshness(quotes)
        self.assertEqual(result["timestamp_valid_count"], 2)
        self.assertEqual(result["timestamp_missing_count"], 1)
        self.assertEqual(result["timestamp_invalid_count"], 1)
        self.assertEqual(result["timestamp_age_median_seconds"], 20.0)
        self.assertEqual(result["timestamp_age_max_seconds"], 30.0)


if __name__ == "__main__":
    unittest.main()
