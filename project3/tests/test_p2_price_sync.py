import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts import server
from scripts import storage
from scripts.theme_catalyst import analyze_theme_movement


class P2PriceSyncTests(unittest.TestCase):
    def _write_inputs(self, root: Path):
        master = root / "data" / "processed" / "toss" / "toss_theme_members_active.csv"
        master.parent.mkdir(parents=True)
        fields = ["thema_grp_cd", "thema_nm", "stk_cd", "stk_nm", "market", "parent_sector_id"]
        with master.open("w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=fields)
            writer.writeheader()
            writer.writerows([
                {"thema_grp_cd": "THEME1", "thema_nm": "테스트 테마", "stk_cd": "000001", "stk_nm": "상승 A"},
                {"thema_grp_cd": "THEME1", "thema_nm": "테스트 테마", "stk_cd": "000002", "stk_nm": "상승 B"},
                {"thema_grp_cd": "THEME1", "thema_nm": "테스트 테마", "stk_cd": "000003", "stk_nm": "보합 C"},
                {"thema_grp_cd": "THEME1", "thema_nm": "테스트 테마", "stk_cd": "000004", "stk_nm": "결측 D"},
            ])

        quotes = root / "data" / "processed" / "toss_quotes"
        quotes.mkdir(parents=True)
        quote_fields = ["stk_cd", "stk_nm", "cur_prc", "change_pct", "timestamp", "currency", "status"]
        with (quotes / "stock_quotes_20261217_100000.csv").open("w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=quote_fields)
            writer.writeheader()
            writer.writerows([
                {"stk_cd": "000001", "stk_nm": "상승 A", "cur_prc": "105", "change_pct": "", "timestamp": "2026-12-17T10:00:00+09:00", "status": "ok"},
                {"stk_cd": "000002", "stk_nm": "상승 B", "cur_prc": "104", "change_pct": "", "timestamp": "2026-12-17T10:00:00+09:00", "status": "ok"},
                {"stk_cd": "000003", "stk_nm": "보합 C", "cur_prc": "99", "change_pct": "", "timestamp": "2026-12-17T10:00:00+09:00", "status": "ok"},
                {"stk_cd": "000004", "stk_nm": "결측 D", "cur_prc": "99", "change_pct": "", "timestamp": "2026-12-17T10:00:00+09:00", "status": "ok"},
            ])

        cache = root / "data" / "cache" / "toss_daily_returns"
        cache.mkdir(parents=True)
        for symbol, price in (("000001", 100), ("000002", 100), ("000003", 99)):
            (cache / f"{symbol}_2026-12-17.json").write_text(json.dumps({
                "status": "ok", "symbol": symbol, "previous_close": price,
                "previous_session": "2026-12-16", "quote_date": "2026-12-17",
            }), encoding="utf-8")

    def test_sync_joins_real_p2_shapes_and_classifies_from_valid_returns(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_inputs(root)
            newer_quotes = root / "data" / "processed" / "toss_quotes" / "stock_quotes_20261217_110000.csv"
            with newer_quotes.open("w", encoding="utf-8-sig", newline="") as fp:
                writer = csv.DictWriter(fp, fieldnames=["stk_cd", "stk_nm", "cur_prc", "change_pct", "timestamp", "currency", "status"])
                writer.writeheader()
                writer.writerows([
                    {"stk_cd": "000001", "stk_nm": "상승 A", "cur_prc": "108", "change_pct": "", "timestamp": "2026-12-17T11:00:00+09:00", "status": "ok"},
                    {"stk_cd": "000002", "stk_nm": "상승 B", "cur_prc": "107", "change_pct": "", "timestamp": "2026-12-17T11:00:00+09:00", "status": "ok"},
                ])
            db = root / "p3-test.db"
            with patch.object(server, "BASE", root), patch.object(server, "kst_today", return_value=date(2026, 12, 17)), patch.object(storage, "DB_PATH", db), patch.object(server, "upsert_theme_data", storage.upsert_theme_data):
                synced = server.sync_project1_data()
                themes = storage.get_themes()
                theme, members, _ = storage.get_theme_detail("THEME1")
                movement = analyze_theme_movement(members)

        self.assertTrue(synced["ok"])
        self.assertEqual(synced["matched_master_quote_symbol_count"], 4)
        self.assertEqual(synced["matched_master_quote_member_count"], 4)
        self.assertEqual(synced["daily_return_symbol_count"], 3)
        self.assertEqual(synced["daily_return_member_count"], 3)
        self.assertEqual(synced["missing_previous_close_symbol_count"], 1)
        self.assertEqual(synced["snapshot_file_count"], 2)
        by_code = {item["stock_code"]: item for item in members}
        self.assertEqual(by_code["000001"]["daily_change_pct"], 8.0)
        self.assertEqual(by_code["000002"]["daily_change_pct"], 7.0)
        self.assertEqual(by_code["000003"]["daily_change_pct"], 0.0)
        self.assertEqual(by_code["000004"]["daily_change_pct"], None)
        self.assertEqual(by_code["000001"]["current_price"], "108")
        self.assertEqual(by_code["000001"]["snapshot_date"], "2026-12-17")
        self.assertEqual(themes[0]["avg_daily_change_pct"], 5.0)
        self.assertEqual(movement["classification"], "THEME_WIDE")
        self.assertEqual(movement["valid_count"], 3)

    def test_old_session_quote_is_not_used_as_today_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_inputs(root)
            rows = [{"thema_grp_cd": "THEME1", "thema_nm": "테스트 테마", "stk_cd": "000001", "stk_nm": "상승 A"}]
            joined = server._attach_p2_daily_prices(rows, root, today=date(2026, 12, 18))

        self.assertEqual(joined["matched_master_quote_symbol_count"], 0)
        self.assertEqual(joined["matched_master_quote_member_count"], 0)
        self.assertIsNone(rows[0].get("flu_rt"))
        self.assertIsNone(rows[0].get("cur_prc"))
        self.assertIsNone(rows[0].get("snapshot_date"))


if __name__ == "__main__":
    unittest.main()
