import io, os, zipfile, unittest
from unittest.mock import patch
from scripts.providers import dart_disclosure_document

class FakeResponse:
    def __init__(self, content): self.content = content
    def raise_for_status(self): pass

class DartDocumentProviderTests(unittest.TestCase):
    def test_extracts_original_xml_from_zip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("document.xml", "<ROOT><BODY>자기주식 신탁계약 해지</BODY></ROOT>")
        with patch.dict(os.environ, {"DART_API_KEY": "x"}), patch("scripts.providers.requests.get", return_value=FakeResponse(buf.getvalue())) as get:
            result = dart_disclosure_document("20261209000529")
        self.assertIn("자기주식", result["text"])
        self.assertEqual(result["receipt_no"], "20261209000529")
        self.assertEqual(get.call_args.kwargs["params"]["rcept_no"], "20261209000529")

    def test_rejects_invalid_receipt_number(self):
        with patch.dict(os.environ, {"DART_API_KEY": "x"}):
            with self.assertRaises(ValueError): dart_disclosure_document("123")

if __name__ == "__main__": unittest.main()
