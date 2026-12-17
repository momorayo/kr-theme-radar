from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import theme_scope_collector as scope

class FakeSession:
    pass

class ThemeScopeTests(unittest.TestCase):
    def setUp(self):
        self.groups = [
            {"thema_grp_cd": str(i), "thema_nm": f"테마{i}"}
            for i in range(1, 143)
        ]

    def _run(self, name):
        def pages(_session, _token, api_id, body, key, max_items=None):
            if api_id == scope.GROUP_API_ID:
                return self.groups[:max_items] if max_items is not None else self.groups
            code = body["thema_grp_cd"]
            return [{"stk_cd": "005930", "stk_nm": "삼성전자"},
                    {"stk_cd": "000660", "stk_nm": "SK하이닉스"}]
        with patch.object(scope.requests, "Session", return_value=FakeSession()), \
             patch.object(scope, "_token", return_value="token"), \
             patch.object(scope, "_pages", side_effect=pages), \
             patch.object(scope.time, "sleep"):
            return scope.collect_theme_scope(Path("."), name)

    def test_T10_returns_exactly_first_10_ranked_themes(self):
        result = self._run("T10")
        self.assertEqual(len(result["themes"]), 10)
        self.assertEqual(result["themes"][0]["source_rank"], 1)
        self.assertEqual(result["themes"][-1]["source_rank"], 10)

    def test_T30_returns_exactly_30_ranked_themes(self):
        self.assertEqual(len(self._run("T30")["themes"]), 30)

    def test_T50_returns_exactly_50_ranked_themes(self):
        self.assertEqual(len(self._run("T50")["themes"]), 50)

    def test_ALL_returns_all_currently_ranked_themes(self):
        result = self._run("ALL")
        self.assertEqual(len(result["themes"]), 142)
        self.assertEqual(result["themes"][-1]["source_rank"], 142)

    def test_invalid_scope_rejected(self):
        with self.assertRaises(ValueError):
            scope.collect_theme_scope(Path("."), "T20")

if __name__ == "__main__":
    unittest.main()
