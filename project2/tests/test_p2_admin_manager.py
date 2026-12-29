import csv
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project2" / "scripts"))
import admin_manager
import member_return_collector
import quote_collector
import theme_scope_collector


class P2AdminManagerTests(unittest.TestCase):
    def _write_master(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        fields = ["thema_grp_cd", "thema_nm", "stk_cd", "stk_nm", "market", "parent_sector_id"]
        with path.open("w", newline="", encoding="utf-8-sig") as fp:
            writer = csv.DictWriter(fp, fieldnames=fields)
            writer.writeheader()
            writer.writerows([
                {"thema_grp_cd": "279", "thema_nm": "테마 A", "stk_cd": "1", "stk_nm": "종목 A"},
                {"thema_grp_cd": "279", "thema_nm": "테마 A", "stk_cd": "000002", "stk_nm": "종목 B"},
                {"thema_grp_cd": "300", "thema_nm": "빈 테마", "stk_cd": "", "stk_nm": ""},
            ])

    def test_theme_refresh_reuses_p1_collector_and_syncs_p2_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            master = temp / "active.csv"
            cache = temp / "data" / "cache" / "toss_sector_stocks"
            progress = []

            def fake_p1_collect(callback):
                if callback:
                    callback("테마 구성 수집", 2, 2)
                self._write_master(master)
                return {"theme_count": 2, "unique_stocks": 2, "master_file": "active.csv"}

            result = admin_manager.refresh_theme_master(
                lambda *args: progress.append(args),
                collector_fn=fake_p1_collect,
                master_path=master,
                cache_dir=cache,
            )

            key = hashlib.sha256(b"KR:279").hexdigest()[:20]
            p2_cache = json.loads((cache / f"{key}.json").read_text(encoding="utf-8"))

            class RankingOnlyClient:
                def __init__(self):
                    pass
                def get(self, path, params=None):
                    if path.endswith("/rankings"):
                        return {"result": {"rankings": [
                            {"rank": 1, "sectorId": "279", "name": "테마 A", "changeRate": "0.01"},
                        ]}}
                    raise AssertionError("P2 should reuse the synced member cache")
                def sector_stocks(self, *args, **kwargs):
                    raise AssertionError("P2 should not fetch members after master sync")

            with patch.object(theme_scope_collector, "TossClient", RankingOnlyClient):
                p2_scope = theme_scope_collector.collect_theme_scope(temp, "T10")

        self.assertEqual(result["p2_sector_cache"], {"theme_count": 2, "membership_count": 2})
        self.assertEqual([row["code"] for row in p2_cache["members"]], ["000001", "000002"])
        self.assertEqual(p2_cache["market_country"], "KR")
        self.assertTrue(progress)
        self.assertEqual([m["code"] for m in p2_scope["themes"][0]["members"]], ["000001", "000002"])
        self.assertEqual(p2_scope["member_cache_hits"], 1)

    def test_clear_only_daily_return_files_and_verify_empty(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "daily"
            cache.mkdir()
            (cache / "000001_2026-12-17.json").write_text("{}", encoding="utf-8")
            (cache / "000002_2026-12-17.tmp").write_text("partial", encoding="utf-8")
            (cache / "notes.json").write_text("keep", encoding="utf-8")
            nested = cache / "nested"
            nested.mkdir()
            (nested / "000003_2026-12-17.json").write_text("keep", encoding="utf-8")

            info = admin_manager.daily_cache_info(cache)
            result = admin_manager.clear_daily_return_cache(cache, confirmed_count=2)

            self.assertEqual(info["cache_file_count"], 1)
            self.assertEqual(info["temporary_file_count"], 1)
            self.assertTrue(result["verified_empty"])
            self.assertEqual(result["deleted_count"], 2)
            self.assertEqual(result["remaining_count"], 0)
            self.assertTrue((cache / "notes.json").exists())
            self.assertTrue((nested / "000003_2026-12-17.json").exists())

    def test_cache_clear_count_mismatch_preserves_files(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            item = cache / "000001_2026-12-17.json"
            item.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                admin_manager.clear_daily_return_cache(cache, confirmed_count=0)
            self.assertTrue(item.exists())

    def test_prefetch_reuses_warm_close_and_fetches_only_cold_symbols(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            master = temp / "master.csv"
            self._write_master(master)
            daily_cache = temp / "daily"
            daily_cache.mkdir()
            warm_path = daily_cache / member_return_collector._cache_path(
                "000001", date(2026, 12, 17)
            ).name
            warm_path.write_text(json.dumps({
                "status": "ok", "symbol": "000001", "previous_close": 100,
                "previous_session": "2026-12-16", "quote_date": "2026-12-17",
            }), encoding="utf-8")

            class FakeCandleClient:
                calls = []
                def get(self, path, params):
                    type(self).calls.append((path, dict(params)))
                    return {"result": {"candles": [
                        {"timestamp": "2026-12-16T00:00:00+09:00", "closePrice": "200"},
                    ]}}

            quote_calls = []
            def fake_quotes(stocks, *, persist, progress_callback):
                quote_calls.append((set(stocks), persist))
                if progress_callback:
                    progress_callback(len(stocks), len(stocks), len(stocks), 0)
                return {
                    "quotes": {
                        "000001": {"cur_prc": "110", "timestamp": "2026-12-17T10:00:00+09:00"},
                        "000002": {"cur_prc": "200", "timestamp": "2026-12-17T10:01:00+09:00"},
                    },
                    "errors": [], "request_count": 1, "request_attempt_count": 1,
                    "retry_count": 0, "elapsed_seconds": 0.02,
                }

            progress = []
            original_read_cache = member_return_collector._read_cache
            with patch.object(member_return_collector, "CACHE_DIR", daily_cache), \
                 patch.object(member_return_collector, "_read_cache", wraps=original_read_cache) as read_cache:
                cold = admin_manager.prefetch_previous_closes(
                    progress.append, master_path=master, quote_fetcher=fake_quotes,
                    client_factory=FakeCandleClient,
                )
                first_call_count = len(FakeCandleClient.calls)
                cold_cache_read_count = read_cache.call_count
                warm = admin_manager.prefetch_previous_closes(
                    progress.append, master_path=master, quote_fetcher=fake_quotes,
                    client_factory=FakeCandleClient,
                )
                warm_cache_read_count = read_cache.call_count - cold_cache_read_count

        self.assertEqual(quote_calls[0][1], False)
        self.assertEqual(cold["universe_symbol_count"], 2)
        self.assertEqual(cold["cache_hit_symbol_count"], 1)
        self.assertEqual(cold["cold_symbol_count"], 1)
        self.assertEqual(cold["candle_lookup_symbol_count"], 1)
        self.assertEqual(cold["success_count"], 2)
        self.assertEqual(first_call_count, 1)
        # One preflight read per symbol; the cold symbol gets one locked
        # recheck to avoid a duplicate request when another worker filled it.
        self.assertEqual(cold_cache_read_count, 3)
        self.assertEqual(warm["cache_hit_symbol_count"], 2)
        self.assertEqual(warm["candle_lookup_symbol_count"], 0)
        self.assertEqual(warm_cache_read_count, 2)
        self.assertEqual(len(FakeCandleClient.calls), first_call_count)
        self.assertEqual(warm["success_count"], 2)
        completed_progress = [item for item in progress if item.get("stage") == "complete"]
        self.assertEqual(completed_progress[0]["new_requests"], 1)
        self.assertEqual(completed_progress[1]["new_requests"], 0)
        self.assertTrue(progress)

    def test_quote_collection_can_fetch_without_writing_processed_artifacts(self):
        class FakePriceClient:
            request_metrics = []
            def __init__(self):
                pass
            def prices(self, symbols):
                return {"result": [
                    {"symbol": symbol, "lastPrice": "100", "timestamp": "2026-12-17T10:00:00+09:00"}
                    for symbol in symbols
                ]}

        with tempfile.TemporaryDirectory() as temp, \
             patch.object(quote_collector, "TossClient", FakePriceClient), \
             patch.object(quote_collector, "ROOT", Path(temp)):
            updates = []
            result = quote_collector.collect_quotes(
                {"000001": "종목 A"}, persist=False,
                progress_callback=lambda *args: updates.append(args),
            )
            output_dir = Path(temp) / "data" / "processed" / "toss_quotes"

        self.assertEqual(result["success_count"], 1)
        self.assertIsNone(result["csv_file"])
        self.assertFalse(output_dir.exists())
        self.assertEqual(updates[-1], (1, 1, 1, 0))


if __name__ == "__main__":
    unittest.main()
