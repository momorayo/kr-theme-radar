import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"project1"/"scripts"))
sys.path.insert(0,str(ROOT/"project2"/"scripts"))
from collector import normalize_sector_rows
from theme_scope_collector import _list
from quote_collector import _records

def test_sector_normalizer_preserves_multi_theme_membership():
    sectors=[{"sectorId":"1","sectorName":"AI"},{"sectorId":"2","sectorName":"반도체"}]
    members={"1":[{"symbol":"005930","stockName":"삼성전자"}],
             "2":[{"symbol":"005930","stockName":"삼성전자"}]}
    rows=normalize_sector_rows(sectors,members)
    assert len(rows)==2
    assert {r["thema_grp_cd"] for r in rows}=={"1","2"}

def test_empty_sector_is_preserved_by_sector_master_even_without_members():
    sectors=[{"sectorId":"1","sectorName":"빈 테마"}]
    assert normalize_sector_rows(sectors,{"1":[]})[0]["thema_grp_cd"]=="1"

def test_ranking_list_adapter_reads_expected_array():
    assert _list({"rankings":[{"sectorId":"1"}]},("rankings","sectors"))==[{"sectorId":"1"}]

def test_prices_list_adapter_reads_expected_array():
    assert _records({"prices":[{"symbol":"005930"}]})==[{"symbol":"005930"}]
