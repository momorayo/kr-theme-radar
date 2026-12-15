import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.analyzer import classify_article, infer_theme_status, build_search_jobs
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
        self.assertEqual(clean_html("뉴스   제목\n추가"), "뉴스 제목 추가")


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


    def test_theme_list_sorted_by_average_daily_change_desc(self):
        storage.upsert_theme_data([
            {"thema_grp_cd": "T1", "thema_nm": "가구", "stk_cd": "000001", "stk_nm": "A사", "flu_rt": "+10.0"},
            {"thema_grp_cd": "T1", "thema_nm": "가구", "stk_cd": "000002", "stk_nm": "B사", "flu_rt": "+6.0"},
            {"thema_grp_cd": "T2", "thema_nm": "반도체", "stk_cd": "000003", "stk_nm": "C사", "flu_rt": "+20.0"},
            {"thema_grp_cd": "T3", "thema_nm": "바이오", "stk_cd": "000004", "stk_nm": "D사"},
        ])
        rows = storage.get_themes()
        self.assertEqual([r["theme_code"] for r in rows], ["T2", "T1", "T3"])
        self.assertAlmostEqual(rows[0]["avg_daily_change_pct"], 20.0)
        self.assertAlmostEqual(rows[1]["avg_daily_change_pct"], 8.0)
        self.assertIsNone(rows[2]["avg_daily_change_pct"])

    def test_p1_daily_change_fields_are_persisted(self):
        storage.upsert_theme_data([
            {"thema_grp_cd": "T2", "thema_nm": "가구", "stk_cd": "000001", "stk_nm": "A사",
             "flu_rt": "+12.50", "cur_prc": "+154400", "acc_trde_qty": "39763", "flu_sig": "2"},
            {"thema_grp_cd": "T2", "thema_nm": "가구", "stk_cd": "000002", "stk_nm": "B사",
             "flu_rt": "-0.30", "cur_prc": "-107000", "acc_trde_qty": "2719", "flu_sig": "5"},
        ])
        _, members, _ = storage.get_theme_detail("T2")
        by_name = {m["stock_name"]: m for m in members}
        self.assertEqual(by_name["A사"]["daily_change_pct"], 12.5)
        self.assertEqual(by_name["B사"]["daily_change_pct"], -0.3)
        self.assertEqual(by_name["A사"]["direction_code"], "2")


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
        path = Path(__file__).resolve().parent / "fixtures" / "theme_keyword_dictionary.json"
        dictionary = ThemeDictionary(path)
        self.assertEqual(len(dictionary.by_code), 142)
        self.assertTrue(dictionary.terms("100"))


    def test_theme_keyword_and_event_required_for_high(self):
        result = classify_article(
            {"title": "FPCB 연성회로기판 수요 증가와 신규 공급계약",
             "description": "관련 제품 생산 확대"},
            "FPCB(연성회로기판)", ["비에이치"],
            ["연성회로기판", "FPCB"], ["THEME"])
        self.assertEqual(result["relevance"], "HIGH")
        self.assertEqual(result["catalyst_scope"], "THEME_WIDE")

    def test_company_mentions_and_generic_event_cannot_be_high_without_theme_term(self):
        result = classify_article(
            {"title": "비에이치 신규 공장 증설 투자",
             "description": "생산능력 확대 계획"},
            "FPCB(연성회로기판)", ["비에이치"],
            ["연성회로기판", "FPCB"], ["COMPANY"])
        self.assertEqual(result["relevance"], "MEDIUM")
        self.assertEqual(result["catalyst_scope"], "COMPANY_SPECIFIC")

    def test_company_name_only_or_generic_disclosure_is_not_theme_catalyst(self):
        result = classify_article(
            {"title": "이브이첨단소재 주식등의 대량보유상황보고서",
             "description": "공시 제출"},
            "FPCB(연성회로기판)", ["이브이첨단소재"],
            ["연성회로기판", "FPCB"], ["DART"])
        self.assertEqual(result["relevance"], "LOW")

    def test_search_jobs_separate_theme_context_and_company_queries(self):
        jobs = build_search_jobs("FPCB", [
            {"stock_name": "비에이치"}, {"stock_name": "뉴프렉스"}
        ], ["연성회로기판", "FPCB", "플렉서블 PCB"])
        theme_jobs = [job[0] for job in jobs if job[1] == "THEME"]
        company_jobs = [job[0] for job in jobs if job[1] == "COMPANY"]
        self.assertEqual(theme_jobs, ["연성회로기판", "FPCB", "플렉서블 PCB"])
        self.assertEqual(company_jobs, ["비에이치", "뉴프렉스"])


    def test_search_jobs_include_theme_context_without_company_names(self):
        jobs = build_search_jobs("컨텐츠_한류", [
            {"stock_name": "A엔터"}, {"stock_name": "B미디어"}
        ], ["한류 콘텐츠", "K-콘텐츠", "K-팝 해외 진출"])
        theme_jobs = [job for job in jobs if job[1] == "THEME"]
        company_jobs = [job for job in jobs if job[1] == "COMPANY"]
        self.assertEqual([job[0] for job in theme_jobs],
                         ["한류 콘텐츠", "K-콘텐츠", "K-팝 해외 진출"])
        self.assertTrue(all(job[2] == "컨텐츠_한류" for job in theme_jobs))
        self.assertFalse(any("A엔터" in job[0] for job in theme_jobs))
        self.assertEqual([job[0] for job in company_jobs], ["A엔터", "B미디어"])

    def test_theme_terms_are_used_in_scoring(self):
        result = classify_article(
            {"title": "FPCB 업황 개선 기대",
             "description": "연성회로기판 수요 확대"},
            "FPCB(연성회로기판)", [],
            ["연성회로기판", "FPCB"], ["THEME"])
        self.assertTrue(result["theme_term_match"])
        self.assertGreater(result["score"], 0)

    def test_hallyu_theme_dictionary_includes_policy_context_queries(self):
        path = Path(__file__).resolve().parents[2] / "data" / "project3" / "theme_keyword_dictionary.json"
        dictionary = ThemeDictionary(path)
        terms = dictionary.terms("285")
        self.assertEqual(terms[:3], ["한한령", "중국 콘텐츠 규제 완화", "한류 콘텐츠"])

    def test_hanhanryeong_policy_article_is_theme_relevant(self):
        result = classify_article(
            {"title": "중국 한한령 해제 기대감…한국 공연 재개 논의",
             "description": "K-콘텐츠 중국 유통 재개 가능성"},
            "컨텐츠_한류", [], ["한한령", "K-콘텐츠"], ["THEME"]
        )
        self.assertEqual(result["relevance"], "HIGH")
        self.assertEqual(result["catalyst_scope"], "THEME_WIDE")

    def test_candidate_terms_are_explainable_not_causality(self):
        result = classify_article({"title": "폴리실리콘 가격 상승", "description": "태양광 원재료 시장"},
                                  "태양광_폴리실리콘", [], ["폴리실리콘"])
        self.assertTrue(result["theme_term_match"])
        self.assertEqual(result["causality_status"], "UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
