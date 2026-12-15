import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.analyzer import classify_article, infer_theme_status
import scripts.storage as storage
from scripts.providers import clean_html, dart_disclosures
from scripts.theme_dictionary import ThemeDictionary


class AnalyzerTests(unittest.TestCase):
    def test_relevance_is_not_causality(self):
        result = classify_article({"title": "반도체 신규 공장 증설 투자", "description": "삼성전자 생산능력 확대"},
                                  "반도체", ["삼성전자"])
        self.assertIn(result["relevance"], {"HIGH", "MEDIUM", "LOW"})
        self.assertEqual(result["causality_status"], "UNVERIFIED")


    def test_company_only_match_is_not_high(self):
        result = classify_article({"title": "삼성전자 신규 투자 발표", "description": "매출 증가"},
                                  "AMOLED 장비", ["삼성전자"], theme_terms=["OLED 증착 장비"])
        self.assertNotEqual(result["relevance"], "HIGH")
        self.assertEqual(result["theme_relevance_basis"], "COMPANY_OR_GENERAL_KEYWORDS_ONLY")

    def test_theme_keyword_match_is_recorded(self):
        result = classify_article({"title": "OLED 증착 장비 공급계약", "description": "신규 수주"},
                                  "AMOLED 장비", ["삼성전자"], theme_terms=["OLED 증착 장비"])
        self.assertIn("OLED 증착 장비", result["theme_keyword_hits"])

    def test_status_requires_articles(self):
        status, _ = infer_theme_status([])
        self.assertEqual(status, "원인 미확인")

    def test_html_cleaning(self):
        self.assertEqual(clean_html("<b>뉴스</b> &nbsp; 제목"), "뉴스 &nbsp; 제목")


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = storage.DB_PATH
        storage.DB_PATH = Path(self.tmp.name) / "test.db"

    def tearDown(self):
        storage.DB_PATH = self.old
        self.tmp.cleanup()

    def test_upsert_and_deduplicate(self):
        count = storage.upsert_theme_data([
            {"thema_grp_cd": "T1", "thema_nm": "반도체", "stk_cd": "005930", "stk_nm": "삼성전자"},
            {"thema_grp_cd": "T1", "thema_nm": "반도체", "stk_cd": "000660", "stk_nm": "SK하이닉스"},
        ])
        self.assertEqual(count, 1)
        article = {"provider": "NAVER", "source_type": "news", "title": "테스트 뉴스",
                   "url": "https://example.com/a", "analysis": {"relevance": "LOW", "score": 1}}
        self.assertEqual(storage.save_articles("T1", [article]), 1)
        self.assertEqual(storage.save_articles("T1", [article]), 0)
        theme, members, articles = storage.get_theme_detail("T1")
        self.assertEqual(len(members), 2)
        self.assertEqual(len(articles), 1)


class ProviderTests(unittest.TestCase):
    @patch.dict("os.environ", {"DART_API_KEY": "test-key"})
    @patch("scripts.providers.requests.get")
    def test_dart_no_data_is_empty(self, mocked_get):
        class Response:
            def raise_for_status(self): pass
            def json(self): return {"status": "013", "message": "조회된 데이타가 없습니다."}
        mocked_get.return_value = Response()
        self.assertEqual(dart_disclosures("005930", {"005930": "00126380"}), [])


if __name__ == "__main__":
    unittest.main()


class ThemeDictionaryTests(unittest.TestCase):
    def test_candidate_dictionary_loads_and_returns_terms(self):
        dictionary = ThemeDictionary(Path(__file__).resolve().parents[2] / "data" / "project3" / "theme_keyword_dictionary.json")
        self.assertTrue(dictionary.available)
        self.assertEqual(len(dictionary.themes), 142)
        self.assertTrue(dictionary.theme_terms("141"))
        self.assertEqual(dictionary.operational_status, "NOT_FOR_PRODUCTION")
