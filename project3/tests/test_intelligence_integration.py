import unittest
from scripts.p3_intelligence.integration import build_event_candidate, related_documents

class IntegrationTests(unittest.TestCase):
    def test_structured_candidate_is_conservative_and_quotes_are_grounded(self):
        article = {"article_id": 1, "title": "반도체 신규 공장 증설 투자", "description": "삼성전자 생산능력 확대", "published_at": "2026-12-10T10:00:00+09:00", "url": "https://example.com/1"}
        analysis = {"categories": [{"category": "투자·증설"}], "matched_stocks": ["삼성전자"]}
        event = build_event_candidate(article, analysis)
        self.assertEqual(event["event_type"], "capital")
        self.assertEqual(event["direction_status"], "UNASSESSED")
        self.assertIsNone(event["factor_score"])
        self.assertEqual(event["evidence_audit"]["verdict"], "REVIEW")

    def test_missing_timezone_or_event_category_skips_candidate(self):
        base = {"title": "기사", "description": "설명", "published_at": "2026-12-10T10:00:00"}
        self.assertIsNone(build_event_candidate(base, {"categories": [{"category": "투자·증설"}]}))
        self.assertIsNone(build_event_candidate({**base, "published_at": "2026-12-10T10:00:00+09:00"}, {"categories": []}))

    def test_dart_compact_date_and_treasury_trust_termination_title(self):
        article = {
            "article_id": 1233,
            "source_type": "dart",
            "provider": "OPENDART",
            "title": "신탁계약해지결과보고서",
            "description": "한샘 공시 · 20261209000537",
            "published_at": "20261209",
            "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261209000537",
        }
        event = build_event_candidate(article, {"categories": [], "matched_stocks": ["한샘"]})
        self.assertIsNotNone(event)
        self.assertEqual(event["event_type"], "capital")
        self.assertEqual(event["published_at"], "2026-12-09T00:00:00+09:00")
        self.assertEqual(event["classification_basis"], "DART_TITLE_RULE:신탁계약")
        self.assertEqual(event["direction"], 0)
        self.assertEqual(event["direction_status"], "UNASSESSED")

    def test_dart_stock_code_is_read_from_raw_json_and_padded(self):
        article = {"article_id": 1234, "source_type": "dart", "title": "주요사항보고서(자기주식취득신탁계약해지결정)",
                   "description": "한샘 공시", "published_at": "20261209",
                   "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261209000529",
                   "raw_json": '{"corp_name":"한샘","stock_code":"9240","rcept_no":"20261209000529"}'}
        event = build_event_candidate(article, {"categories": [], "matched_stocks": ["한샘"]})
        self.assertEqual(event["ticker"], "009240")
        self.assertEqual(event["issuer_name"], "한샘")
        self.assertEqual(event["source_document"]["status"], "NOT_FETCHED")
        self.assertEqual(event["evidence_audit"]["verdict"], "UNVERIFIED")

    def test_original_document_excerpt_upgrades_evidence_scope(self):
        article = {"article_id": 1235, "source_type": "dart", "title": "주요사항보고서(자기주식취득신탁계약해지결정)",
                   "description": "한샘 공시", "published_at": "20261209",
                   "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261209000529",
                   "raw_json": {"corp_name":"한샘","stock_code":"009240","rcept_no":"20261209000529"},
                   "source_document_text": "회사는 자기주식취득 신탁계약을 해지하기로 결정하였다."}
        event = build_event_candidate(article, {"categories": [], "matched_stocks": ["한샘"]})
        self.assertEqual(event["ticker"], "009240")
        self.assertEqual(event["source_document"]["status"], "FETCHED")
        self.assertIn("OPEN_DART_ORIGINAL_XML", event["source_document"]["evidence_scope"])
        self.assertTrue(event["evidence_audit"]["supported_quotes"])

    def test_dart_document_status_is_preserved_after_fetch(self):
        article = {"article_id": 1236, "source_type": "dart", "title": "주요사항보고서(자기주식취득신탁계약해지결정)",
                   "description": "한샘 공시", "published_at": "20261209",
                   "raw_json": {"corp_name":"한샘","stock_code":"009240","rcept_no":"20261209000529"}}
        event = build_event_candidate(article, {"categories": [], "source_document": {"status": "FETCHED", "receipt_no": "20261209000529", "files": ["document.xml"]}})
        self.assertEqual(event["source_document"]["status"], "FETCHED")
        self.assertEqual(event["source_document"]["receipt_no"], "20261209000529")
        self.assertEqual(event["source_document"]["files"], ["document.xml"])

    def test_dart_unrecognized_title_does_not_force_event(self):
        article = {"article_id": 5, "source_type": "dart", "title": "일반사항", "description": "공시", "published_at": "20261209"}
        self.assertIsNone(build_event_candidate(article, {"categories": []}))

    def test_compact_date_is_not_assumed_for_non_dart_sources(self):
        article = {"article_id": 6, "source_type": "news", "title": "반도체 투자", "description": "증설", "published_at": "20261209"}
        self.assertIsNone(build_event_candidate(article, {"categories": [{"category": "투자·증설"}]}))

    def test_related_docs_excludes_self(self):
        rows = [
            {"article_id": 1, "title": "HBM 반도체 증설", "description": "메모리 생산 투자", "published_at": "2026-12-10", "source_type": "news"},
            {"article_id": 2, "title": "HBM 반도체 수요 증가", "description": "메모리 시장", "published_at": "2026-12-09", "source_type": "news", "url": "https://example.com/2"},
        ]
        result = related_documents(rows[0], rows)
        self.assertTrue(result)
        self.assertEqual(result[0]["article_id"], "2")

if __name__ == "__main__":
    unittest.main()
