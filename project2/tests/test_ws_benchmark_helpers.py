import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "kiwoom_ws_quote_test"))
import test_kiwoom_ws_quotes as ws_test


def test_load_latest_codes_prefers_current_toss_quotes(tmp_path, monkeypatch):
    toss = tmp_path / "data" / "processed" / "toss_quotes"
    legacy = tmp_path / "data" / "processed" / "project2_quotes"
    toss.mkdir(parents=True); legacy.mkdir(parents=True)
    for path, code in [(legacy / "stock_quotes_newer_mtime.csv", "000001"), (toss / "stock_quotes_old_mtime.csv", "005930")]:
        with path.open("w", newline="", encoding="utf-8-sig") as fp:
            writer = csv.DictWriter(fp, fieldnames=["stk_cd"])
            writer.writeheader(); writer.writerow({"stk_cd": code})
        import os, time
        os.utime(path, (time.time() + (10 if path.parent == legacy else 0),) * 2)
    monkeypatch.setattr(ws_test, "ROOT", tmp_path)
    codes, source = ws_test.load_latest_codes()
    assert codes == ["005930"]
    assert source.parent.name == "toss_quotes"


def test_load_latest_codes_normalizes_and_deduplicates(tmp_path, monkeypatch):
    path = tmp_path / "quotes.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=["stk_cd"])
        writer.writeheader()
        writer.writerows([{"stk_cd": "5930"}, {"stk_cd": "005930"}, {"stk_cd": "000660"}])
    monkeypatch.setattr(ws_test, "ROOT", tmp_path)
    codes, source = ws_test.load_latest_codes(str(path))
    assert codes == ["005930", "000660"]


def test_parse_real_message_only_counts_requested_0b_with_price():
    received = {}
    ws_test.parse_real_message({"trnm": "REAL", "data": [
        {"type": "0B", "item": "005930", "values": {"10": "+70000", "12": "+1.25"}},
        {"type": "0B", "item": "000660", "values": {"12": "+0.5"}},
        {"type": "0A", "item": "000660", "values": {"10": "+100000"}},
    ]}, {"005930", "000660"}, received)
    assert list(received) == ["005930"]
    assert received["005930"]["flu_rt"] == "+1.25"
