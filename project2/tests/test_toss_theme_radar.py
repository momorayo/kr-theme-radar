import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
sys.path.insert(0, str(ROOT / "project2" / "scripts"))
import theme_scope_collector as scope_mod
import quote_collector as quote_mod
import analyzer


class FakeClient:
    calls = []
    def __init__(self): pass
    def get(self, path, params=None):
        self.calls.append((path, params))
        if path.endswith("/rankings"):
            return {"result": {"rankings": [
                {"rank": 1, "id": "169", "name": "반도체", "changeRate": "0.025", "tradingAmount": "1000000000"},
                {"rank": 2, "id": "823", "name": "인공지능", "changeRate": "0.018", "tradingAmount": "500000000"},
                {"rank": 3, "id": "87", "name": "IT", "changeRate": "0.01", "tradingAmount": "300000000"},
            ]}}
        raise AssertionError(path)
    def sector_stocks(self, sector_id, market_country="KR"):
        self.calls.append((f"stocks:{sector_id}", {"marketCountry": market_country}))
        data = {
            "169": [{"symbol": "005930", "name": "삼성전자"}, {"symbol": "000660", "name": "SK하이닉스"}],
            "823": [{"symbol": "005930", "name": "삼성전자"}],
            "87": [{"symbol": "035420", "name": "NAVER"}],
        }
        return {"result": {"stocks": data[sector_id]}}


class FakeQuoteClient:
    def __init__(self): pass
    def prices(self, symbols):
        return {"result": [
            {"symbol": s, "lastPrice": "70000" if s == "005930" else "190000", "timestamp": "2026-12-15T10:00:00+09:00", "currency": "KRW"}
            for s in symbols
        ]}


class TossThemeRadarTests(unittest.TestCase):
    def setUp(self):
        FakeClient.calls = []

    def test_sector_rank_required_params_and_top_n(self):
        with tempfile.TemporaryDirectory() as td, patch.object(scope_mod, "TossClient", FakeClient):
            result = scope_mod.collect_theme_scope(Path(td), "T10")
        self.assertEqual(len(result["themes"]), 3)
        self.assertEqual(FakeClient.calls[0], ("/api/v1/sectors/rankings", {"type": "TOP_GAINERS", "marketCountry": "KR", "duration": "1d"}))
        self.assertEqual(result["themes"][0]["sector_change_pct"], 2.5)
        self.assertEqual(result["themes"][0]["members"][0]["code"], "005930")

    def test_all_scope_is_all_returned_rankings_not_all_300_taxonomy_sectors(self):
        with tempfile.TemporaryDirectory() as td, patch.object(scope_mod, "TossClient", FakeClient):
            result = scope_mod.collect_theme_scope(Path(td), "ALL")
        self.assertEqual(len(result["themes"]), 3)
        self.assertIn("최대 100개", result["all_scope_note"])

    def test_quote_only_selected_members_and_batch_schema(self):
        with patch.object(quote_mod, "TossClient", FakeQuoteClient), patch.object(quote_mod, "ROOT", Path(tempfile.mkdtemp())):
            result = quote_mod.collect_quotes({"005930": "삼성전자", "000660": "SK하이닉스"})
        self.assertEqual(result["success_count"], 2)
        self.assertEqual(result["quotes"]["005930"]["cur_prc"], "70000")
        self.assertEqual(result["quotes"]["005930"]["timestamp"], "2026-12-15T10:00:00+09:00")

    def test_analyzer_deduplicates_prices_but_preserves_theme_membership(self):
        themes = [
            {"code": "169", "name": "반도체", "source_rank": 1, "sector_change_pct": 2.5, "trading_amount": 1000, "members": [{"code": "005930", "name": "삼성전자"}, {"code": "000660", "name": "SK하이닉스"}]},
            {"code": "823", "name": "인공지능", "source_rank": 2, "sector_change_pct": 1.8, "trading_amount": 500, "members": [{"code": "005930", "name": "삼성전자"}]},
        ]
        captured = {}
        def fake_quotes(stocks):
            captured.update(stocks)
            return {"quotes": {"005930": {"cur_prc": "70000", "timestamp": "t", "status": "ok", "currency": "KRW"}, "000660": {"cur_prc": "190000", "timestamp": "t", "status": "ok", "currency": "KRW"}}, "collected_at": "t", "success_count": 2, "failure_count": 0, "request_count": 1, "csv_file": "x.csv"}
        with tempfile.TemporaryDirectory() as td, patch.object(analyzer, "RESULT_DIR", Path(td)), patch.object(analyzer, "collect_theme_scope", return_value={"themes": themes, "rank_collected_count": 3, "scope": "T10", "ranking_type": "TOP_GAINERS", "duration": "1d", "all_scope_note": "note", "ranking_raw_file": "raw.json"}), patch.object(analyzer, "collect_quotes", side_effect=fake_quotes):
            result = analyzer.analyze("T10")
        self.assertEqual(len(captured), 2)
        self.assertEqual(result["unique_stock_count"], 2)
        self.assertEqual(result["membership_count"], 3)
        self.assertEqual(result["duplicate_pairs_removed"], 1)
        self.assertEqual(result["themes"][0]["mean_return"], 2.5)
        self.assertEqual(result["themes"][1]["members"][0]["price"], "70000")


    def test_sector_members_are_cached_and_reused_on_next_run(self):
        class CountingClient(FakeClient):
            member_call_count = 0
            def sector_stocks(self, sector_id, market_country="KR"):
                type(self).member_call_count += 1
                return super().sector_stocks(sector_id, market_country)
        with tempfile.TemporaryDirectory() as td, patch.object(scope_mod, "TossClient", CountingClient):
            first = scope_mod.collect_theme_scope(Path(td), "T10")
            calls_after_first = CountingClient.member_call_count
            second = scope_mod.collect_theme_scope(Path(td), "T10")
        self.assertEqual(first["member_cache_misses"], 3)
        self.assertEqual(second["member_cache_hits"], 3)
        self.assertEqual(CountingClient.member_call_count, calls_after_first)
        self.assertEqual(len(second["themes"]), 3)

    def test_partial_failure_keeps_successful_sector_cache_for_retry_run(self):
        class OneTimeFailureClient(FakeClient):
            failed_once = False
            member_ids = []
            def sector_stocks(self, sector_id, market_country="KR"):
                type(self).member_ids.append(sector_id)
                if sector_id == "823" and not type(self).failed_once:
                    type(self).failed_once = True
                    raise RuntimeError("HTTP 429 rate-limit-exceeded")
                return super().sector_stocks(sector_id, market_country)
        with tempfile.TemporaryDirectory() as td, patch.object(scope_mod, "TossClient", OneTimeFailureClient):
            try:
                scope_mod.collect_theme_scope(Path(td), "T10")
            except RuntimeError as exc:
                self.assertIn("구성 종목 조회", str(exc))
            else:
                self.fail("first run should report the temporary failure")
            first_run_calls = list(OneTimeFailureClient.member_ids)
            OneTimeFailureClient.member_ids.clear()
            result = scope_mod.collect_theme_scope(Path(td), "T10")
        self.assertEqual(len(result["themes"]), 3)
        self.assertEqual(OneTimeFailureClient.member_ids, ["823"])


if __name__ == "__main__":
    unittest.main()
