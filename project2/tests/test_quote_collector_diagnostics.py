import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import quote_collector


class DiagnosticPriceClient:
    def __init__(self):
        self.request_metrics = []

    def prices(self, symbols):
        return {"result": [
            {"symbol": "000001", "lastPrice": "100", "timestamp": "2026-12-18T09:00:00+09:00"},
            {"symbol": "000002", "lastPrice": None, "timestamp": "2026-12-18T09:00:00+09:00"},
            {"symbol": "000003", "lastPrice": "300", "timestamp": None},
            {"symbol": "999999", "lastPrice": "1", "timestamp": "2026-12-18T09:00:00+09:00"},
        ]}


class QuoteCollectorDiagnosticsTests(unittest.TestCase):
    def test_counts_matched_rows_invalid_fields_and_unmatched_rows(self):
        stocks = {"000001": "one", "000002": "two", "000003": "three"}
        with patch.object(quote_collector, "TossClient", DiagnosticPriceClient):
            with patch.object(quote_collector, "ROOT", Path(tempfile.mkdtemp())):
                result = quote_collector.collect_quotes(stocks, persist=False)

        diagnostic = result["diagnostics"]
        self.assertEqual(diagnostic["requested_symbol_count"], 3)
        self.assertEqual(diagnostic["raw_response_row_count"], 4)
        self.assertEqual(diagnostic["matched_symbol_count"], 3)
        self.assertEqual(diagnostic["valid_price_and_timestamp_count"], 1)
        self.assertEqual(diagnostic["missing_price_count"], 1)
        self.assertEqual(diagnostic["missing_timestamp_count"], 1)
        self.assertEqual(diagnostic["unmatched_response_row_count"], 1)
        self.assertEqual(result["success_count"], 3)
        self.assertEqual(result["failure_count"], 0)


if __name__ == "__main__":
    unittest.main()
