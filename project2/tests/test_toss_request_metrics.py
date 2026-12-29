from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))

from toss_client import TossClient


class FakeLimiter:
    def __init__(self):
        self.waits = [0.12, 0.03]
        self.events = []

    def acquire(self, group):
        return self.waits.pop(0) if self.waits else 0.0

    def observe(self, group, headers, status):
        pass

    def log_event(self, **kwargs):
        self.events.append(kwargs)

    def apply_429_cooldown(self, group, seconds):
        pass

    def record_response(self, **kwargs):
        self.events.append({"type": "response", **kwargs})


class FakeResponse:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.ok = 200 <= status < 400
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self):
        self.responses = [
            FakeResponse(429, {"error": {"code": "RATE_LIMIT"}}, {"Retry-After": "0.5"}),
            FakeResponse(200, {"result": []}),
        ]

    def get(self, *args, **kwargs):
        return self.responses.pop(0)


def test_get_records_request_and_retry_metrics(monkeypatch):
    import toss_client

    monkeypatch.setattr(toss_client.random, "uniform", lambda *_: 0.0)
    client = TossClient.__new__(TossClient)
    client.rate_limiter = FakeLimiter()
    client.session = FakeSession()
    client.work_id = "test-work"
    client.request_metrics = []
    client.token = lambda: "test-token"

    payload = client.get("/api/v1/sectors/test/stocks", {"marketCountry": "KR"})

    assert payload == {"result": []}
    assert len(client.request_metrics) == 1
    metric = client.request_metrics[0]
    assert metric["path"] == "/api/v1/sectors/test/stocks"
    assert metric["attempts"] == 2
    assert metric["retry_count"] == 1
    assert metric["rate_limiter_wait_seconds"] == 0.15
    assert metric["http_elapsed_seconds"] >= 0
    assert metric["client_total_seconds"] >= metric["http_elapsed_seconds"]
