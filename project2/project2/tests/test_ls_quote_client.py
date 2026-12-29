import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project2" / "scripts"))
import ls_quote_client


class FakeResponse:
    status_code = 200
    def raise_for_status(self):
        pass
    def json(self):
        return {"t8407OutBlock1": [
            {"shcode": "005930", "hname": "삼성전자", "price": "183700", "jnilclose": "180000", "diff": "2.06"},
            {"shcode": "0004V0", "hname": "테스트", "price": "4695", "jnilclose": "4600", "diff": "2.07"},
        ]}


class FakeSession:
    def __init__(self):
        self.calls = []
    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse()
    def close(self):
        pass


class LSQuoteClientTests(unittest.TestCase):
    def test_batch_limit_and_alphanumeric_code(self):
        session = FakeSession()
        client = ls_quote_client.LSQuoteClient(session=session, token_provider=lambda: "token",
            rate_limiter=ls_quote_client.RequestSpacingLimiter(0))
        # Mock each request to return rows for its requested subset.
        symbols = [f"{i:06d}" for i in range(101)]
        symbols[0] = "0004V0"
        def response_for(url, **kwargs):
            session.calls.append((url, kwargs))
            block = kwargs["json"]["t8407InBlock"]
            codes = [block["shcode"][i:i+6] for i in range(0, len(block["shcode"]), 6)]
            return type("R", (), {"raise_for_status":lambda self:None,
                "json":lambda self:{"t8407OutBlock1":[{"shcode":c,"price":"100","jnilclose":"95","diff":"5.26"} for c in codes]}})()
        session.post = response_for
        result = client.prices(symbols)["result"]
        self.assertEqual(client.request_count, 3)
        self.assertEqual([len(c[1]["json"]["t8407InBlock"]["shcode"])//6 for c in session.calls], [50, 50, 1])
        self.assertEqual(result[0]["stk_cd"], "0004V0")
        self.assertEqual(result[0]["previous_close"], 95.0)
        self.assertEqual(result[0]["change_pct_source"], "ls_t8407_diff")
        self.assertEqual(session.calls[0][0], "https://openapi.ls-sec.co.kr:8080/stock/market-data")

    def test_env_file_loads_values_without_overriding_process_environment(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text(
                "LS_APP_KEY=file-key\nLS_APP_SECRET=\"file-secret\"\nLS_API_HOST=https://file.example # comment\n",
                encoding="utf-8",
            )
            with unittest.mock.patch.dict(os.environ, {"LS_APP_KEY": "process-key"}, clear=True):
                loaded = ls_quote_client._load_project_env(env_file)
                self.assertEqual(loaded, env_file)
                self.assertEqual(os.environ["LS_APP_KEY"], "process-key")
                self.assertEqual(os.environ["LS_APP_SECRET"], "file-secret")
                self.assertEqual(os.environ["LS_API_HOST"], "https://file.example")

    def test_auth_env_missing_fails_without_secrets(self):
        with unittest.mock.patch.dict("os.environ", {"LS_APP_KEY":"", "LS_APP_SECRET":""}):
            with self.assertRaises(ls_quote_client.LSAuthenticationError):
                ls_quote_client.LSQuoteClient(session=FakeSession())

    def test_market_url_uses_absolute_ls_host(self):
        session = FakeSession()
        client = ls_quote_client.LSQuoteClient(session=session, token_provider=lambda: "token",
            rate_limiter=ls_quote_client.RequestSpacingLimiter(0))
        client.prices(["005930"])
        self.assertEqual(session.calls[0][0], "https://openapi.ls-sec.co.kr:8080/stock/market-data")

    def test_custom_host_is_read_at_client_creation(self):
        session = FakeSession()
        with unittest.mock.patch.dict("os.environ", {"LS_API_HOST":"https://example.test:8080/"}):
            client = ls_quote_client.LSQuoteClient(session=session, token_provider=lambda: "token",
                rate_limiter=ls_quote_client.RequestSpacingLimiter(0))
            client.prices(["005930"])
        self.assertEqual(session.calls[0][0], "https://example.test:8080/stock/market-data")

    def test_oauth_http_error_reports_status_and_body_without_secret(self):
        import requests
        class ErrorSession(FakeSession):
            def post(self, url, **kwargs):
                response = requests.Response()
                response.status_code = 401
                response._content = b'{"rsp_msg":"invalid appkey","appsecretkey":"do-not-show"}'
                error = requests.HTTPError("401 Client Error", response=response)
                raise error
        with unittest.mock.patch.dict("os.environ", {"LS_APP_KEY":"my-key", "LS_APP_SECRET":"do-not-show"}):
            with self.assertRaises(ls_quote_client.LSAuthenticationError) as caught:
                ls_quote_client.LSQuoteClient(session=ErrorSession())
        message = str(caught.exception)
        self.assertIn("HTTP 401", message)
        self.assertIn("invalid appkey", message)
        self.assertNotIn("do-not-show", message)


if __name__ == "__main__":
    unittest.main()
