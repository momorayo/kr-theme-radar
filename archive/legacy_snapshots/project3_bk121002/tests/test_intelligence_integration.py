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
