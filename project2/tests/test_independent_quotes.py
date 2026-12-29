import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import analyzer

class P2TossRadarTests(unittest.TestCase):
 def test_selected_theme_members_are_quoted_once_and_membership_is_preserved(self):
  themes=[
   {"code":"T1","name":"반도체","source_rank":1,"sector_change_pct":2.5,"trading_amount":100,"members":[{"code":"005930","name":"삼성전자"}]},
   {"code":"T2","name":"AI","source_rank":2,"sector_change_pct":1.2,"trading_amount":80,"members":[{"code":"005930","name":"삼성전자"}]},
  ]
  captured={}
  def fake(stocks):
   captured.update(stocks)
   return {"quotes":{"005930":{"stk_nm":"삼성전자","cur_prc":"70000","timestamp":"t","status":"ok"}},"collected_at":"t","success_count":1,"failure_count":0,"request_count":1}
  scope={"themes":themes,"rank_collected_count":2,"scope":"T10","ranking_type":"TOP_GAINERS","duration":"1d","all_scope_note":"note","ranking_raw_file":"raw.json"}
  with tempfile.TemporaryDirectory() as td, patch.object(analyzer,"RESULT_DIR",Path(td)/"results"), patch.object(analyzer,"collect_theme_scope",return_value=scope), patch.object(analyzer,"collect_quotes",side_effect=fake):
   result=analyzer.analyze("T10")
  self.assertEqual(len(captured),1)
  self.assertEqual(result["theme_count"],2)
  self.assertEqual(result["unique_stock_count"],1)
  self.assertEqual(result["membership_count"],2)
  self.assertEqual(result["duplicate_pairs_removed"],1)
  self.assertEqual(result["themes"][0]["mean_return"],2.5)
  self.assertEqual(result["themes"][1]["members"][0]["price"],"70000")

if __name__=="__main__":unittest.main()
