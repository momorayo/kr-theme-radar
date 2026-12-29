import sys
import sqlite3
import threading
import multiprocessing
import os
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
from toss_rate_limiter import SharedRateLimiter, rate_group_for_path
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
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
    def get(self, *args, **kwargs):
        self.calls += 1
        return self.responses.pop(0)

def _client(tmp_path, session):
    with patch.dict(os.environ, {
        "TOSS_RATE_LIMIT_DB": str(tmp_path / "shared.sqlite3"),
        "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
    }, clear=False):
        client = TossClient(client_id="id", client_secret="secret", session=session)
    client._token = "test-token"
    client._expires_at = 10**12
    return client

def test_get_retries_429_then_succeeds(tmp_path):
    session = Session([
        Response(429, {"error": {"code": "rate-limit-exceeded", "requestId": "rid-1"}}, {"Retry-After": "0.5"}),
        Response(200, {"result": {"ok": True}}),
    ])
    client = _client(tmp_path, session)
    with patch.object(client.rate_limiter, "apply_429_cooldown"):
        result = client.get("/api/v1/test")
    assert result["result"]["ok"] is True
    assert session.calls == 2
    con = sqlite3.connect(client.rate_limiter.db_path)
    event_rows = con.execute("SELECT status_code, request_id, retry_after FROM request_events ORDER BY id").fetchall()
    con.close()
    assert event_rows[0] == (429, "rid-1", "0.5")

def test_get_stops_after_bounded_429_retries(tmp_path):
    from toss_client import MAX_429_RETRIES
    session = Session([Response(429, {"error": {"code": "rate-limit-exceeded"}})
                       for _ in range(MAX_429_RETRIES + 1)])
    client = _client(tmp_path, session)
    with patch("toss_client.MAX_429_RETRIES", 1), patch.object(client.rate_limiter, "apply_429_cooldown"):
        try:
            client.get("/api/v1/test")
        except Exception as exc:
            assert "HTTP 429" in str(exc)
        else:
            raise AssertionError("expected final HTTP 429")
    assert session.calls == 2

def test_rate_group_mapping_uses_confirmed_market_data_groups():
    assert rate_group_for_path("/api/v1/prices") == "MARKET_DATA"
    assert rate_group_for_path("/api/v1/candles") == "MARKET_DATA_CHART"
    assert rate_group_for_path("/api/v1/sectors/279/stocks") == "SECTOR_DATA_UNSPECIFIED"

def test_headers_update_shared_group_state(tmp_path):
    limiter = SharedRateLimiter(tmp_path / "headers.sqlite3", min_interval_seconds=0)
    limiter.observe("MARKET_DATA", {
        "X-RateLimit-Limit": "10", "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": "2", "Retry-After": "1"
    }, 429)
    con = sqlite3.connect(limiter.db_path)
    row = con.execute("SELECT limit_value, remaining_value, reset_seconds, blocked_until FROM rate_state").fetchone()
    con.close()
    assert row[0:3] == ("10", "0", 2.0)
    assert row[3] >= time.time() + 1.8

def test_concurrent_callers_share_one_request_gate(tmp_path):
    limiter_a = SharedRateLimiter(tmp_path / "shared.sqlite3", min_interval_seconds=0.08)
    limiter_b = SharedRateLimiter(tmp_path / "shared.sqlite3", min_interval_seconds=0.08)
    stamps = []
    lock = threading.Lock()
    def worker(limiter):
        limiter.acquire("MARKET_DATA")
        with lock:
            stamps.append(time.monotonic())
    threads = [threading.Thread(target=worker, args=(limiter_a if i % 2 else limiter_b,))
               for i in range(5)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    stamps.sort()
    assert len(stamps) == 5
    assert all((b - a) >= 0.065 for a, b in zip(stamps, stamps[1:]))

def test_request_events_include_pid_work_id_and_header_columns(tmp_path):
    limiter = SharedRateLimiter(tmp_path / "events.sqlite3", min_interval_seconds=0)
    limiter.log_event(work_id="work123", attempt=2, method="GET", path="/api/v1/prices",
                      rate_group="MARKET_DATA", status_code=200,
                      headers={"Retry-After": "3", "X-RateLimit-Limit": "8",
                               "X-RateLimit-Remaining": "4", "X-RateLimit-Reset": "1"},
                      elapsed_ms=12.3, request_id="req-9")
    con = sqlite3.connect(limiter.db_path)
    row = con.execute("""SELECT pid, work_id, attempt, request_id, retry_after,
        x_ratelimit_limit, x_ratelimit_remaining, x_ratelimit_reset
        FROM request_events""").fetchone()
    con.close()
    assert row[0] > 0 and row[1:4] == ("work123", 2, "req-9")
    assert row[4:] == ("3", "8", "4", "1")


def _process_gate_worker(db_path, queue):
    limiter = SharedRateLimiter(db_path, min_interval_seconds=0.07)
    limiter.acquire("PROCESS_SHARED")
    queue.put(time.time())

def test_separate_processes_share_sqlite_gate(tmp_path):
    db_path = str(tmp_path / "multi-process.sqlite3")
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    processes = [ctx.Process(target=_process_gate_worker, args=(db_path, queue)) for _ in range(4)]
    for process in processes:
        process.start()
    stamps = [queue.get(timeout=10) for _ in processes]
    for process in processes:
        process.join(timeout=10)
        assert process.exitcode == 0
    stamps.sort()
    assert all((b - a) >= 0.055 for a, b in zip(stamps, stamps[1:]))


def test_oauth_token_is_shared_and_refreshed_once(tmp_path):
    limiter1 = SharedRateLimiter(tmp_path / "tokens.sqlite3", min_interval_seconds=0)
    limiter2 = SharedRateLimiter(tmp_path / "tokens.sqlite3", min_interval_seconds=0)
    calls = []
    def fetch():
        calls.append(1)
        return "shared-access-token", 3600
    token1, _ = limiter1.get_or_refresh_token("client-fingerprint", fetch)
    token2, _ = limiter2.get_or_refresh_token("client-fingerprint", fetch)
    assert token1 == token2 == "shared-access-token"
    assert len(calls) == 1


def test_oauth_fetcher_can_use_same_database_without_self_lock(tmp_path):
    limiter = SharedRateLimiter(tmp_path / "oauth-no-self-lock.sqlite3", min_interval_seconds=0)
    calls = []
    def fetch():
        # OAuth fetch records its own request through the same SQLite DB.
        limiter.acquire("AUTH")
        limiter.log_event(work_id="oauth-work", attempt=1, method="POST",
                          path="/oauth2/token", rate_group="AUTH", status_code=200,
                          headers={}, elapsed_ms=3.0)
        calls.append(1)
        return "token-from-fetch", 3600
    token, _ = limiter.get_or_refresh_token("client-key", fetch)
    assert token == "token-from-fetch"
    assert calls == [1]


def _token_worker(db_path, queue):
    limiter = SharedRateLimiter(db_path, min_interval_seconds=0)
    def fetch():
        time.sleep(0.15)
        return "one-shared-token", 3600
    token, _ = limiter.get_or_refresh_token("shared-client", fetch)
    queue.put(token)


def test_concurrent_processes_refresh_oauth_token_once(tmp_path):
    db_path = str(tmp_path / "oauth-multiprocess.sqlite3")
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue()
    processes = [ctx.Process(target=_token_worker, args=(db_path, queue)) for _ in range(6)]
    for process in processes:
        process.start()
    tokens = [queue.get(timeout=15) for _ in processes]
    for process in processes:
        process.join(timeout=15)
        assert process.exitcode == 0
    assert tokens == ["one-shared-token"] * 6
