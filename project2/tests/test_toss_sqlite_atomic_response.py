from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project1" / "scripts"))
from toss_rate_limiter import SharedRateLimiter  # noqa: E402


class AtomicResponseWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "rate.sqlite3"
        self.limiter = SharedRateLimiter(self.db, min_interval_seconds=0)

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self):
        with closing(sqlite3.connect(self.db)) as con:
            state = con.execute(
                "SELECT rate_group, blocked_until, limit_value, remaining_value, reset_seconds "
                "FROM rate_state WHERE rate_group='SECTOR_DATA_UNSPECIFIED'"
            ).fetchone()
            events = con.execute(
                "SELECT work_id, attempt, method, path, rate_group, status_code, request_id, "
                "retry_after, x_ratelimit_limit, x_ratelimit_remaining, x_ratelimit_reset, "
                "elapsed_ms, error_code FROM request_events ORDER BY id"
            ).fetchall()
        return state, events

    def test_success_response_writes_state_and_event(self):
        self.limiter.record_response(
            work_id="work-a", attempt=1, method="GET", path="/api/v1/sectors/rankings",
            rate_group="SECTOR_DATA_UNSPECIFIED", status_code=200,
            headers={"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "12",
                     "X-RateLimit-Reset": "5", "X-Request-Id": "req-1"},
            elapsed_ms=123.4,
        )
        state, events = self._rows()
        self.assertEqual(state[0], "SECTOR_DATA_UNSPECIFIED")
        self.assertEqual(state[2:], ("60", "12", 5.0))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][:7], (
            "work-a", 1, "GET", "/api/v1/sectors/rankings",
            "SECTOR_DATA_UNSPECIFIED", 200, "req-1"
        ))
        self.assertEqual(events[0][8:12], ("60", "12", "5", 123.4))

    def test_429_response_persists_cooldown_and_event_together(self):
        self.limiter.record_response(
            work_id="work-b", attempt=2, method="GET", path="/api/v1/prices",
            rate_group="MARKET_DATA", status_code=429,
            headers={"Retry-After": "7", "X-RateLimit-Limit": "10",
                     "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9"},
            elapsed_ms=45.6, error_code="RATE_LIMITED", request_id="req-429",
        )
        with closing(sqlite3.connect(self.db)) as con:
            state = con.execute(
                "SELECT blocked_until, limit_value, remaining_value, reset_seconds "
                "FROM rate_state WHERE rate_group='MARKET_DATA'"
            ).fetchone()
            event_count = con.execute("SELECT COUNT(*) FROM request_events").fetchone()[0]
            event = con.execute(
                "SELECT status_code, request_id, retry_after, error_code "
                "FROM request_events"
            ).fetchone()
        self.assertGreater(state[0], 0)
        self.assertEqual(state[1:], ("10", "0", 9.0))
        self.assertEqual(event_count, 1)
        self.assertEqual(event, (429, "req-429", "7", "RATE_LIMITED"))

    def test_legacy_methods_remain_available(self):
        self.limiter.observe("AUTH", {}, 200)
        self.limiter.log_event(
            work_id="legacy", attempt=1, method="POST", path="/oauth2/token",
            rate_group="AUTH", status_code=200, headers={}, elapsed_ms=1.0,
        )
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute(
                "SELECT COUNT(*) FROM request_events WHERE work_id='legacy'"
            ).fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
