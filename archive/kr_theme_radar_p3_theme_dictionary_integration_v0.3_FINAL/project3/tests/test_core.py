import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.analyzer import classify_article, infer_theme_status
from scripts.theme_dictionary import ThemeDictionary
import scripts.storage as storage
from scripts.providers import clean_html, dart_disclosures, naver_news


class AnalyzerTests(unittest.TestCase):
    def test_relevance_is_not_causality(self):
        result = classify_article({"title": "반도체 신규 공장 증설 투자", "description": "삼성전자 생산능력 확대"},
                                  "반도체", ["삼성전자"])
        self.assertIn(result["relevance"], {"HIGH", "MEDIUM", "LOW"})
        self.assertEqual(result["causality_status"], "UNVERIFIED")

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

    @patch.dict("os.environ", {"NAVER_CLIENT_ID": "id-test", "NAVER_CLIENT_SECRET": "secret-test"})
    @patch("scripts.providers.requests.get")
    def test_naver_uses_api_hub_endpoint_and_headers(self, mocked_get):
        class Response:
            def raise_for_status(self): pass
            def json(self):
                return {"items": [{"title": "<b>HBM</b> 뉴스", "description": "설명",
                                   "originallink": "https://example.com/a",
                                   "link": "https://n.news.naver.com/a",
                                   "pubDate": "Wed, 10 Dec 2026 09:00:00 +0900"}]}
        mocked_get.return_value = Response()
        rows = naver_news("HBM", display=30)
        args, kwargs = mocked_get.call_args
        self.assertEqual(args[0], "https://naverapihub.apigw.ntruss.com/search/v1/news")
        self.assertEqual(kwargs["headers"]["X-NCP-APIGW-API-KEY-ID"], "id-test")
        self.assertEqual(kwargs["headers"]["X-NCP-APIGW-API-KEY"], "secret-test")
        self.assertEqual(rows[0]["title"], "HBM 뉴스")


class ThemeDictionaryTests(unittest.TestCase):
    def test_dictionary_loads_142_unique_themes(self):
        path = Path(__file__).resolve().parents[2] / "data" / "project3" / "theme_keyword_dictionary.json"
        dictionary = ThemeDictionary(path)
        self.assertEqual(len(dictionary.by_code), 142)
        self.assertTrue(dictionary.terms("100"))

    def test_candidate_terms_are_explainable_not_causality(self):
        result = classify_article({"title": "폴리실리콘 가격 상승", "description": "태양광 원재료 시장"},
                                  "태양광_폴리실리콘", [], ["폴리실리콘"])
        self.assertTrue(result["theme_term_match"])
        self.assertEqual(result["causality_status"], "UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
