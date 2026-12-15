from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import theme_scope_collector as scope

class FakeSession: pass

class FastRankTests(unittest.TestCase):
    def setUp(self):
        self.groups=[{"thema_grp_cd":str(i),"thema_nm":f"테마{i}"} for i in range(1,143)]

    def _fake_post_pages(self, page_size=20):
        calls=[]
        def fake_post(_session,_token,api_id,body,cont_yn="N",next_key=""):
            calls.append((api_id,cont_yn,next_key))
            if api_id==scope.GROUP_API_ID:
                start=int(next_key or 0); batch=self.groups[start:start+page_size]
                end=start+len(batch); more=end<len(self.groups)
                return ({"thema_grp":batch},"Y" if more else "N",str(end) if more else "")
            code=body["thema_grp_cd"]
            return ({"thema_comp_stk":[{"stk_cd":"005930","stk_nm":"삼성전자"}]},"N","")
        return fake_post,calls

    def _run(self, selected_scope, page_size=20):
        fake,calls=self._fake_post_pages(page_size)
        with patch.object(scope.requests,"Session",return_value=FakeSession()), \
             patch.object(scope,"_token",return_value="token"), \
             patch.object(scope,"_post",side_effect=fake), \
             patch.object(scope.time,"sleep"):
            result=scope.collect_theme_scope(Path("."),selected_scope)
        return result,calls

    def test_T10_stops_after_first_rank_page_when_page_has_10(self):
        result,calls=self._run("T10",20)
        self.assertEqual(len(result["themes"]),10)
        self.assertEqual(result["rank_collected_count"],10)
        self.assertEqual(sum(1 for x in calls if x[0]==scope.GROUP_API_ID),1)
        self.assertEqual(result["themes"][-1]["source_rank"],10)

    def test_T10_requests_next_page_only_if_first_page_has_too_few(self):
        result,calls=self._run("T10",5)
        self.assertEqual(len(result["themes"]),10)
        self.assertEqual(sum(1 for x in calls if x[0]==scope.GROUP_API_ID),2)

    def test_T30_stops_when_30_ranks_collected(self):
        result,calls=self._run("T30",20)
        self.assertEqual(len(result["themes"]),30)
        self.assertEqual(sum(1 for x in calls if x[0]==scope.GROUP_API_ID),2)

    def test_ALL_reads_all_rank_pages(self):
        result,calls=self._run("ALL",20)
        self.assertEqual(len(result["themes"]),142)
        self.assertEqual(sum(1 for x in calls if x[0]==scope.GROUP_API_ID),8)

if __name__=="__main__": unittest.main()
