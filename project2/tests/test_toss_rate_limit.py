import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
from toss_client import TossClient

class Response:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._payload = payload
        self.headers = headers or {}
        self.text = str(payload)
    def json(self):
        return self._payload

class Session:
    def __init__(self, responses): self.responses = list(responses); self.calls = 0
    def get(self, *args, **kwargs):
        self.calls += 1
        return self.responses.pop(0)


def test_get_retries_429_then_succeeds(tmp_path):
    session = Session([
        Response(429, {"error": {"code": "rate-limit-exceeded"}}, {"Retry-After": "1"}),
        Response(200, {"result": {"ok": True}}),
    ])
    client = TossClient(client_id="id", client_secret="secret", session=session)
    client._token = "test-token"
    client._expires_at = 10**12
    from toss_rate_limiter import SharedRateLimiter
    client.rate_limiter = SharedRateLimiter(tmp_path / "rate.sqlite3", min_interval_seconds=0)
    with patch.object(client.rate_limiter, "apply_429_cooldown"):
        result = client.get("/api/v1/test")
    assert result["result"]["ok"] is True
    assert session.calls == 2


def test_get_stops_after_bounded_429_retries(tmp_path):
    from toss_client import MAX_429_RETRIES
    session = Session([Response(429, {"error": {"code": "rate-limit-exceeded"}}) for _ in range(MAX_429_RETRIES + 1)])
    client = TossClient(client_id="id", client_secret="secret", session=session)
    client._token = "test-token"
    client._expires_at = 10**12
    from toss_rate_limiter import SharedRateLimiter
    client.rate_limiter = SharedRateLimiter(tmp_path / "rate.sqlite3", min_interval_seconds=0)
    with patch.object(client.rate_limiter, "apply_429_cooldown"):
        try:
            client.get("/api/v1/test")
        except Exception as exc:
            assert "HTTP 429" in str(exc)
        else:
            raise AssertionError("expected final HTTP 429")
    assert session.calls == MAX_429_RETRIES + 1
