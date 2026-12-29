import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "project1" / "scripts"))
from toss_rate_limiter import rate_group_for_path  # noqa: F401
from toss_client import TossClient


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.payload = payload or {"items": [{"id": "1"}]}
        self.headers = headers or {"X-Request-Id": "unit-req"}

    def json(self):
        return self.payload

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError("synthetic HTTP failure")


class TossClientMetricsTests(unittest.TestCase):
    def make_client(self):
        client = TossClient.__new__(TossClient)
        client.session = Mock()
        client.session.get.return_value = FakeResponse()
        client._token = "test-token"
        client._expires_at = 10**20
        client.token_metrics = []
        client.request_metrics = []
        client.work_id = "unit-test"
        client.rate_limiter = Mock()
        client.rate_limiter.acquire.return_value = 0.0
        client.rate_limiter.record_response.return_value = None
        return client

    def test_get_records_combined_sqlite_write_metric(self):
        client = self.make_client()
        payload = client.get("/api/v1/sectors/rankings", {"type": "TOP_GAINERS"})
        self.assertIn("items", payload)
        self.assertEqual(len(client.request_metrics), 1)
        metric = client.request_metrics[0]
        self.assertEqual(metric["path"], "/api/v1/sectors/rankings")
        self.assertEqual(metric["attempts"], 1)
        self.assertEqual(metric["request_attempt_count"], 1)
        self.assertEqual(metric["retry_count"], 0)
        self.assertEqual(metric["final_http_status"], 200)
        attempt = metric["last_attempt"]
        for key in ("limiter_call_seconds", "token_call_seconds", "http_seconds",
                    "response_json_for_status_seconds", "record_response_seconds",
                    "sqlite_write_transactions", "status_code"):
            self.assertIn(key, attempt)
        self.assertEqual(attempt["sqlite_write_transactions"], 1)
        client.rate_limiter.record_response.assert_called_once()
        client.rate_limiter.observe.assert_not_called()
        client.rate_limiter.log_event.assert_not_called()
        self.assertNotIn("Authorization", str(metric))
        self.assertNotIn("test-token", str(metric))

    def test_get_records_retry_attempts_and_actual_inter_attempt_wait(self):
        client = self.make_client()
        client.session.get.side_effect = [
            FakeResponse(429, {"error": {"code": "limited"}}, {"Retry-After": "0.5"}),
            FakeResponse(200),
        ]
        client.rate_limiter.apply_429_cooldown = Mock()
        with patch("toss_client.random.uniform", return_value=0.0):
            payload = client.get("/api/v1/prices", {"symbols": "005930"})
        self.assertIn("items", payload)
        metric = client.request_metrics[0]
        self.assertEqual(metric["request_attempt_count"], 2)
        self.assertEqual(metric["retry_count"], 1)
        self.assertEqual(metric["final_http_status"], 200)
        self.assertEqual(len(metric["attempt_details"]), 2)
        self.assertEqual(len(metric["retries"]), 1)
        self.assertIsNotNone(metric["retries"][0]["actual_wait_seconds"])
        client.rate_limiter.apply_429_cooldown.assert_called_once()

    def test_get_records_network_failure_without_exception_text(self):
        client = self.make_client()
        client.session.get.side_effect = ConnectionError("synthetic private connection detail")
        with self.assertRaises(ConnectionError):
            client.get("/api/v1/prices")
        metric = client.request_metrics[0]
        self.assertEqual(metric["request_attempt_count"], 1)
        self.assertEqual(metric["failure_phase"], "http_request")
        self.assertEqual(metric["attempt_details"][0]["error_type"], "ConnectionError")
        self.assertNotIn("synthetic private connection detail", str(metric))


if __name__ == "__main__":
    unittest.main()
