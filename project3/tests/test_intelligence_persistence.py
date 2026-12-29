import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import storage


class IntelligencePersistenceTests(unittest.TestCase):
    def test_intelligence_fields_merge_without_overwriting_base_analysis(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "catalyst.db"
            with patch.object(storage, "DB_PATH", db):
                con = storage.connect()
                con.execute("INSERT INTO themes(theme_code,theme_name) VALUES('250','가구')")
                con.execute("INSERT INTO articles(provider,source_type,title,collected_at,content_hash) VALUES('NAVER','news','테스트 기사',?,'hash1')",
                            (storage.now(),))
                article_id = con.execute("SELECT article_id FROM articles").fetchone()[0]
                base = {"relevance":"HIGH","score":7,"categories":[{"category":"투자·증설"}]}
                con.execute("INSERT INTO theme_article_links(theme_code,article_id,relevance,score,analysis_json) VALUES('250',?,?,?,?)",
                            (article_id, "HIGH", 7, json.dumps(base, ensure_ascii=False)))
                con.commit()
                con.close()

                changed = storage.save_intelligence_analysis("250", [{
                    "article_id": article_id,
                    "analysis": {"intelligence_event":{"event_type":"capital"},
                                 "related_documents":[{"article_id":"2","retrieval_score":0.5}],
                                 "source_document":{"status":"FETCHED","receipt_no":"20261209000529"}}
                }])
                self.assertEqual(changed, 1)
                _, _, rows = storage.get_theme_detail("250")
                analysis = rows[0]["analysis"]
                self.assertEqual(analysis["relevance"], "HIGH")
                self.assertEqual(analysis["score"], 7)
                self.assertIn("categories", analysis)
                self.assertEqual(analysis["intelligence_event"]["event_type"], "capital")
                self.assertEqual(analysis["related_documents"][0]["article_id"], "2")
                self.assertEqual(analysis["source_document"]["status"], "FETCHED")
                self.assertEqual(analysis["source_document"]["receipt_no"], "20261209000529")


if __name__ == "__main__":
    unittest.main()
