import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import analyzer

class P2IndependentTests(unittest.TestCase):
 def _scope(self, themes):
  return {"themes":themes,"rank_collected_count":len(themes),"selected_theme_count":len(themes),"scope":"T10"}
 def test_master_price_fields_are_not_used_and_quote_is_direct(self):
  themes=[{"code":"T1","name":"테스트","source_rank":1,"members":[{"code":"005930","name":"삼성전자"}]}]
  quotes={"quotes":{"005930":{"stk_nm":"삼성전자","cur_prc":"70000","flu_rt":"1.25","trde_qty":"1000","status":"ok"}},"collected_at":"2026-01-01T09:00:00+09:00","success_count":1,"failure_count":0}
  with tempfile.TemporaryDirectory() as td, patch.object(analyzer,"RESULT_DIR",Path(td)/"results"), patch.object(analyzer,"collect_theme_scope",return_value=self._scope(themes)), patch.object(analyzer,"collect_quotes",return_value=quotes):
   result=analyzer.analyze("T10")
  self.assertEqual(result["themes"][0]["mean_return"],1.25)
  self.assertEqual(result["themes"][0]["members"][0]["price"],"70000")
 def test_duplicate_stock_is_quoted_once_but_counted_in_each_theme(self):
  themes=[{"code":"T1","name":"A","source_rank":1,"members":[{"code":"005930","name":"삼성전자"}]},{"code":"T2","name":"B","source_rank":2,"members":[{"code":"005930","name":"삼성전자"}]}]
  captured={}
  def fake(stocks):
   captured.update(stocks)
   return {"quotes":{"005930":{"stk_nm":"삼성전자","cur_prc":"70000","flu_rt":"1","trde_qty":"10","status":"ok"}},"collected_at":"x","success_count":1,"failure_count":0}
  with tempfile.TemporaryDirectory() as td, patch.object(analyzer,"RESULT_DIR",Path(td)/"results"), patch.object(analyzer,"collect_theme_scope",return_value=self._scope(themes)), patch.object(analyzer,"collect_quotes",side_effect=fake):
   result=analyzer.analyze("T10")
  self.assertEqual(len(captured),1)
  self.assertEqual(result["theme_count"],2)
  self.assertEqual(result["unique_stock_count"],1)
  self.assertEqual([x["source_rank"] for x in result["themes"]],[1,2])
if __name__=="__main__":unittest.main()
