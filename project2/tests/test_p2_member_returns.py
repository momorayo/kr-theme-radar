import importlib.util, json, sys, tempfile, unittest
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
sys.path.insert(0, str(ROOT / "project2" / "scripts"))
import quote_collector
import analyzer
import member_return_collector
_server_spec = importlib.util.spec_from_file_location(
    "p2_server_for_member_return_tests", ROOT / "project2" / "scripts" / "server.py"
)
server = importlib.util.module_from_spec(_server_spec)
_server_spec.loader.exec_module(server)


class FakePriceClient:
    def __init__(self):
        pass
    def prices(self, symbols):
        rows = {
            "000001": {"symbol": "000001", "lastPrice": "110", "previousClose": "100", "timestamp": "2026-12-15T10:01:59+09:00", "currency": "KRW"},
            "000002": {"symbol": "000002", "lastPrice": "98", "changePct": "-2.0", "timestamp": "2026-12-15T10:02:59+09:00", "currency": "KRW"},
            "000003": {"symbol": "000003", "lastPrice": "100", "timestamp": "2026-12-15T10:03:59+09:00", "currency": "KRW"},
        }
        return {"result": [rows[s] for s in symbols]}


class P2MemberReturnTests(unittest.TestCase):
    def test_quote_collector_derives_pct_only_with_previous_close_or_rate(self):
        with patch.object(quote_collector, "TossClient", FakePriceClient), \
             patch.object(quote_collector, "ROOT", Path(tempfile.mkdtemp())):
            result = quote_collector.collect_quotes({"000001": "A", "000002": "B", "000003": "C"})
        self.assertAlmostEqual(result["quotes"]["000001"]["change_pct"], 10.0)
        self.assertAlmostEqual(result["quotes"]["000002"]["change_pct"], -2.0)
        self.assertIsNone(result["quotes"]["000003"]["change_pct"])

    def test_theme_member_statistics(self):
        stats = analyzer._theme_member_stats([
            {"code": "1", "name": "상승", "change_pct": 3.0},
            {"code": "2", "name": "하락", "change_pct": -1.0},
            {"code": "3", "name": "보합", "change_pct": 0.0},
            {"code": "4", "name": "미확인", "change_pct": None},
        ])
        self.assertAlmostEqual(stats["member_mean_return"], 2.0 / 3.0)
        self.assertAlmostEqual(stats["median_return"], 0.0)
        self.assertEqual((stats["up_count"], stats["down_count"], stats["flat_count"]), (1, 1, 1))
        self.assertAlmostEqual(stats["up_ratio"], 100.0 / 3.0)
        self.assertEqual(stats["return_coverage_count"], 3)
        self.assertEqual(stats["best_stock"]["code"], "1")
        self.assertEqual(stats["worst_stock"]["code"], "2")

    def test_no_quote_rate_is_not_fabricated(self):
        self.assertIsNone(quote_collector._change_percent({"symbol": "000001", "lastPrice": "100"}, "100"))

    def test_valid_quote_rate_is_reused_without_daily_candle_request(self):
        class NoNetworkClient:
            def __init__(self):
                self.calls = 0
            def get(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError("unexpected candle request")

        client = NoNetworkClient()
        quotes = {
            "000001": {
                "price": "98", "change_pct": "-2.5",
                "timestamp": "2026-12-17T10:00:00+09:00",
            },
        }
        result = member_return_collector.collect_member_returns(quotes, client=client)
        self.assertEqual(result["000001"]["change_pct"], -2.5)
        self.assertEqual(result["000001"]["status"], "ok")
        self.assertEqual(client.calls, 0)

    def test_saved_previous_close_is_reused_and_missing_values_stay_missing(self):
        class NoNetworkClient:
            def __init__(self):
                self.calls = 0
            def get(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError("unexpected candle request")

        with tempfile.TemporaryDirectory() as temp:
            cache_dir = Path(temp)
            cache_path = cache_dir / member_return_collector._cache_path(
                "000001", date(2026, 12, 17)
            ).name
            cache_path.write_text(json.dumps({
                "status": "ok", "previous_close": 100,
                "previous_session": "2026-12-16", "quote_date": "2026-12-17",
            }), encoding="utf-8")
            client = NoNetworkClient()
            quotes = {
                "000001": {"price": "110", "timestamp": "2026-12-17T10:00:00+09:00"},
                "000002": {"price": None, "timestamp": "2026-12-17T10:00:00+09:00"},
            }
            metrics = {}
            with patch.object(member_return_collector, "CACHE_DIR", cache_dir):
                result = member_return_collector.collect_member_returns(quotes, client=client, metrics=metrics)

        self.assertEqual(result["000001"]["change_pct"], 10.0)
        self.assertEqual(result["000001"]["previous_close"], 100.0)
        self.assertIsNone(result["000002"]["change_pct"])
        self.assertEqual(result["000002"]["status"], "missing_current_price")
        self.assertEqual(client.calls, 0)
        self.assertEqual(metrics["cache_hit_symbol_count"], 1)
        self.assertEqual(metrics["candle_lookup_symbol_count"], 0)
        self.assertEqual(metrics["return_calculation_seconds"] >= 0, True)

    def test_missing_current_price_and_missing_timestamp_have_distinct_statuses(self):
        quotes = {
            "000001": {"price": None, "timestamp": "2026-12-17T10:00:00+09:00"},
            "000002": {"price": "100", "timestamp": None},
        }
        result = member_return_collector.collect_member_returns(quotes, client=object())
        self.assertEqual(result["000001"]["status"], "missing_current_price")
        self.assertEqual(result["000002"]["status"], "missing_timestamp")
        self.assertIsNone(result["000001"]["change_pct"])
        self.assertIsNone(result["000002"]["change_pct"])

    def test_daily_cache_rejects_mismatched_symbol_date_or_nonprior_session(self):
        with tempfile.TemporaryDirectory() as temp:
            cache_path = Path(temp) / "000001_2026-12-17.json"
            base = {
                "status": "ok", "symbol": "000001", "previous_close": 100,
                "previous_session": "2026-12-16", "quote_date": "2026-12-17",
            }
            cache_path.write_text(json.dumps(base), encoding="utf-8")
            self.assertIsNotNone(member_return_collector._read_cache(
                cache_path, symbol="000001", quote_date=date(2026, 12, 17)
            ))
            for key, value in (
                ("symbol", "000002"),
                ("quote_date", "2026-12-18"),
                ("previous_session", "2026-12-17"),
            ):
                invalid = dict(base, **{key: value})
                cache_path.write_text(json.dumps(invalid), encoding="utf-8")
                self.assertIsNone(member_return_collector._read_cache(
                    cache_path, symbol="000001", quote_date=date(2026, 12, 17)
                ))

    def test_bounded_workers_fetch_only_cache_misses_and_write_compatible_cache(self):
        state = {"active": 0, "max_active": 0, "calls": [], "lock": threading.Lock()}

        class FakeConcurrentClient:
            def get(self, path, params):
                with state["lock"]:
                    state["active"] += 1
                    state["max_active"] = max(state["max_active"], state["active"])
                    state["calls"].append((path, dict(params)))
                time.sleep(0.02)
                with state["lock"]:
                    state["active"] -= 1
                return {"result": {"candles": [
                    {"timestamp": "2026-12-16T00:00:00+09:00", "closePrice": "100"},
                ]}}

        with tempfile.TemporaryDirectory() as temp:
            cache_dir = Path(temp)
            quotes = {
                f"{index:06d}": {
                    "price": str(100 + index),
                    "timestamp": "2026-12-17T10:00:00+09:00",
                }
                for index in range(1, 9)
            }
            cached_path = cache_dir / member_return_collector._cache_path(
                "000001", date(2026, 12, 17)
            ).name
            cached_path.write_text(json.dumps({
                "status": "ok", "previous_close": 100,
                "previous_session": "2026-12-16", "quote_date": "2026-12-17",
            }), encoding="utf-8")

            with patch.object(member_return_collector, "CACHE_DIR", cache_dir), \
                 ThreadPoolExecutor(max_workers=4) as executor:
                result = member_return_collector.collect_member_returns(
                    quotes,
                    executor=executor,
                    client_factory=FakeConcurrentClient,
                )
            written_cache_files = {path.name for path in cache_dir.glob("*.json")}

        self.assertEqual(len(result), 8)
        self.assertEqual(result["000001"]["change_pct"], 1.0)
        self.assertTrue(all(item["status"] == "ok" for item in result.values()))
        self.assertEqual(len(state["calls"]), 7)
        self.assertTrue(all(path == "/api/v1/candles" for path, _ in state["calls"]))
        self.assertEqual({params["symbol"] for _, params in state["calls"]}, set(quotes) - {"000001"})
        self.assertGreater(state["max_active"], 1)
        self.assertLessEqual(state["max_active"], 4)
        self.assertTrue(all(params["interval"] == "1d" for _, params in state["calls"]))
        self.assertEqual(
            written_cache_files,
            {f"{symbol}_2026-12-17.json" for symbol in set(quotes)},
        )

    def test_concurrent_same_symbol_requests_share_one_candle_fetch(self):
        state = {"calls": 0, "lock": threading.Lock()}

        class FakeConcurrentClient:
            def get(self, path, params):
                with state["lock"]:
                    state["calls"] += 1
                time.sleep(0.04)
                return {"result": {"candles": [
                    {"timestamp": "2026-12-16T00:00:00+09:00", "closePrice": "100"},
                ]}}

        with tempfile.TemporaryDirectory() as temp:
            quote = {"000001": {
                "price": "101", "timestamp": "2026-12-17T10:00:00+09:00",
            }}
            with patch.object(member_return_collector, "CACHE_DIR", Path(temp)):
                with ThreadPoolExecutor(max_workers=2) as executor_a, \
                     ThreadPoolExecutor(max_workers=2) as executor_b:
                    first = executor_a.submit(
                        member_return_collector.collect_member_returns,
                        quote, executor=executor_a, client_factory=FakeConcurrentClient,
                    )
                    second = executor_b.submit(
                        member_return_collector.collect_member_returns,
                        quote, executor=executor_b, client_factory=FakeConcurrentClient,
                    )
                    result_a, result_b = first.result(), second.result()

        self.assertEqual(state["calls"], 1)
        self.assertEqual(result_a["000001"]["change_pct"], 1.0)
        self.assertEqual(result_b["000001"]["change_pct"], 1.0)

    def test_parallel_candle_error_is_isolated_and_not_cached(self):
        class PartialFailureClient:
            def get(self, path, params):
                if params["symbol"] == "000001":
                    raise RuntimeError("mock network failure")
                return {"result": {"candles": [
                    {"timestamp": "2026-12-16T00:00:00+09:00", "closePrice": "100"},
                ]}}

        with tempfile.TemporaryDirectory() as temp:
            cache_dir = Path(temp)
            quotes = {
                symbol: {"price": "101", "timestamp": "2026-12-17T10:00:00+09:00"}
                for symbol in ("000001", "000002")
            }
            with patch.object(member_return_collector, "CACHE_DIR", cache_dir), \
                 ThreadPoolExecutor(max_workers=2) as executor:
                result = member_return_collector.collect_member_returns(
                    quotes, executor=executor, client_factory=PartialFailureClient
                )

            self.assertFalse((cache_dir / "000001_2026-12-17.json").exists())
            self.assertTrue((cache_dir / "000002_2026-12-17.json").exists())

        self.assertEqual(result["000001"]["status"], "candle_error: mock network failure")
        self.assertIsNone(result["000001"]["change_pct"])
        self.assertEqual(result["000002"]["change_pct"], 1.0)

    def test_incremental_return_batches_update_matching_theme_summaries(self):
        result = {"themes": [
            {"code": "A", "members": [
                {"code": "000001", "name": "one", "change_pct": None},
                {"code": "000002", "name": "two", "change_pct": None},
            ]},
            {"code": "B", "members": [
                {"code": "000003", "name": "three", "change_pct": 5.0},
            ], "member_mean_return": 5.0, "up_ratio": 100.0},
        ]}
        server._apply_member_returns(result, {
            "000001": {"change_pct": 2.0, "status": "ok"},
        })
        self.assertEqual(result["themes"][0]["member_mean_return"], 2.0)
        self.assertEqual(result["themes"][0]["up_ratio"], 100.0)
        self.assertEqual(result["themes"][1]["member_mean_return"], 5.0)

        server._apply_member_returns(result, {
            "000002": {"change_pct": -1.0, "status": "ok"},
        })
        self.assertEqual(result["themes"][0]["member_mean_return"], 0.5)
        self.assertEqual(result["themes"][0]["up_ratio"], 50.0)


if __name__ == "__main__":
    unittest.main()
