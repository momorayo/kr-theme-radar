from __future__ import annotations

"""Cross-process Toss API request coordination backed by SQLite.

No provider quota is hard-coded. A small client-side minimum interval is a
safety throttle only; response headers update shared cooldown state.
"""
import json
import hashlib
import os
import random
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

HEADER_NAMES = (
    "Retry-After",
    "X-RateLimit-Limit",
    "X-RateLimit-Remaining",
    "X-RateLimit-Reset",
)

def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")

def _float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None

def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    number = _float(value)
    if number is not None:
        return max(0.0, number)
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None

def rate_group_for_path(path: str) -> str:
    """Map only groups confirmed by Toss's current public OpenAPI reference.

    Sector endpoints used by the radar are not present in the currently
    retrievable public OpenAPI JSON, so they share an explicit conservative
    local bucket instead of being assigned a guessed provider group.
    """
    p = path.split("?", 1)[0]
    if p == "/api/v1/prices" or p in {
        "/api/v1/orderbook", "/api/v1/trades", "/api/v1/price-limits"
    }:
        return "MARKET_DATA"
    if p == "/api/v1/candles":
        return "MARKET_DATA_CHART"
    if p.startswith("/api/v1/sectors"):
        return "SECTOR_DATA_UNSPECIFIED"
    if p == "/api/v1/rankings":
        return "RANKING_UNSPECIFIED"
    if p == "/oauth2/token":
        return "AUTH"
    return "OTHER_UNSPECIFIED"

class SharedRateLimiter:
    def __init__(self, db_path: str | Path, min_interval_seconds: float | None = None,
                 poll_seconds: float = 0.05):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        configured = os.getenv("TOSS_RATE_MIN_INTERVAL_SECONDS", "0.25")
        self.min_interval = max(0.0, float(
            configured if min_interval_seconds is None else min_interval_seconds
        ))
        self.poll_seconds = max(0.01, poll_seconds)
        self._init_db()
        try:
            if os.name != "nt":
                os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _connect(self):
        con = sqlite3.connect(str(self.db_path), timeout=30, isolation_level=None)
        con.execute("PRAGMA busy_timeout=30000")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _write(self, operation, *, attempts: int = 8):
        """Run a short write transaction with bounded SQLITE_BUSY recovery."""
        delay = 0.05
        for attempt in range(attempts):
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                result = operation(con)
                con.commit()
                return result
            except sqlite3.OperationalError as exc:
                try:
                    con.rollback()
                except sqlite3.Error:
                    pass
                message = str(exc).lower()
                if "locked" not in message and "busy" not in message:
                    raise
                if attempt == attempts - 1:
                    raise
            except Exception:
                try:
                    con.rollback()
                except sqlite3.Error:
                    pass
                raise
            finally:
                con.close()
            time.sleep(delay + random.uniform(0, delay * 0.25))
            delay = min(delay * 2, 1.0)
        raise sqlite3.OperationalError("database is locked")

    def _init_db(self):
        con = self._connect()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("""
                CREATE TABLE IF NOT EXISTS rate_state (
                    rate_group TEXT PRIMARY KEY,
                    last_request_at REAL NOT NULL DEFAULT 0,
                    blocked_until REAL NOT NULL DEFAULT 0,
                    limit_value TEXT,
                    remaining_value TEXT,
                    reset_seconds REAL,
                    updated_at TEXT
                )
            """)
            con.execute("""
                CREATE TABLE IF NOT EXISTS request_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL, epoch REAL NOT NULL, pid INTEGER NOT NULL,
                    work_id TEXT NOT NULL, attempt INTEGER NOT NULL,
                    method TEXT NOT NULL, path TEXT NOT NULL, rate_group TEXT NOT NULL,
                    status_code INTEGER, request_id TEXT,
                    retry_after TEXT, x_ratelimit_limit TEXT,
                    x_ratelimit_remaining TEXT, x_ratelimit_reset TEXT,
                    elapsed_ms REAL, error_code TEXT
                )
            """)
            con.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON request_events(epoch)")
            con.execute("""
                CREATE TABLE IF NOT EXISTS shared_tokens (
                    client_key TEXT PRIMARY KEY,
                    access_token TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            con.execute("""
                CREATE TABLE IF NOT EXISTS token_refresh_locks (
                    client_key TEXT PRIMARY KEY,
                    owner TEXT NOT NULL,
                    lease_until REAL NOT NULL
                )
            """)
        finally:
            con.close()

    def get_or_refresh_token(self, client_key: str, fetcher):
        """Refresh once across processes without holding a DB write lock during HTTP."""
        owner = f"{os.getpid()}-{uuid.uuid4().hex}"
        while True:
            now = time.time()
            con = self._connect()
            should_fetch = False
            try:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT access_token, expires_at FROM shared_tokens WHERE client_key=?",
                    (client_key,)
                ).fetchone()
                if row and float(row[1]) > now + 60:
                    con.commit()
                    return row[0], float(row[1])
                lock = con.execute(
                    "SELECT owner, lease_until FROM token_refresh_locks WHERE client_key=?",
                    (client_key,)
                ).fetchone()
                if lock is None or float(lock[1]) <= now:
                    con.execute("""
                        INSERT INTO token_refresh_locks(client_key, owner, lease_until)
                        VALUES (?,?,?)
                        ON CONFLICT(client_key) DO UPDATE SET
                            owner=excluded.owner, lease_until=excluded.lease_until
                    """, (client_key, owner, now + 45.0))
                    con.commit()
                    should_fetch = True
                else:
                    con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()

            if should_fetch:
                try:
                    # Crucial: network I/O must never run inside a SQLite transaction.
                    token, expires_in = fetcher()
                    expires_at = time.time() + max(60.0, float(expires_in))
                    def save(con):
                        current = con.execute(
                            "SELECT owner FROM token_refresh_locks WHERE client_key=?",
                            (client_key,)
                        ).fetchone()
                        if not current or current[0] != owner:
                            raise RuntimeError("OAuth 토큰 갱신 소유권이 만료되었습니다. 재시도하세요.")
                        con.execute("""
                            INSERT INTO shared_tokens(client_key, access_token, expires_at, updated_at)
                            VALUES (?,?,?,?)
                            ON CONFLICT(client_key) DO UPDATE SET
                                access_token=excluded.access_token,
                                expires_at=excluded.expires_at,
                                updated_at=excluded.updated_at
                        """, (client_key, token, expires_at, _now_iso()))
                        con.execute("DELETE FROM token_refresh_locks WHERE client_key=? AND owner=?",
                                    (client_key, owner))
                    self._write(save)
                    return token, expires_at
                except Exception:
                    def release(con):
                        con.execute("DELETE FROM token_refresh_locks WHERE client_key=? AND owner=?",
                                    (client_key, owner))
                    self._write(release)
                    raise
            time.sleep(0.1 + random.uniform(0, 0.1))

    def acquire(self, rate_group: str) -> float:
        """Atomically reserve a request slot across all processes."""
        waited = 0.0
        while True:
            now = time.time()
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT last_request_at, blocked_until, remaining_value, reset_seconds "
                    "FROM rate_state WHERE rate_group=?", (rate_group,)
                ).fetchone()
                if row is None:
                    last, blocked = 0.0, 0.0
                    con.execute("INSERT INTO rate_state(rate_group, updated_at) VALUES (?,?)",
                                (rate_group, _now_iso()))
                    remaining, reset = None, None
                else:
                    last, blocked, remaining, reset = row
                due = max(float(blocked or 0), float(last or 0) + self.min_interval)
                if due <= now:
                    con.execute(
                        "UPDATE rate_state SET last_request_at=?, updated_at=? WHERE rate_group=?",
                        (now, _now_iso(), rate_group)
                    )
                    con.commit()
                    return waited
                con.rollback()
                delay = max(self.poll_seconds, min(due - now, 1.0))
            finally:
                con.close()
            time.sleep(delay)
            waited += delay

    def observe(self, rate_group: str, headers: Any, status_code: int):
        h = headers or {}
        values = {name: h.get(name) for name in HEADER_NAMES}
        now = time.time()
        retry_after = _retry_after_seconds(values["Retry-After"])
        reset = _float(values["X-RateLimit-Reset"])
        remaining = _float(values["X-RateLimit-Remaining"])
        blocked_for = retry_after if status_code == 429 and retry_after is not None else 0.0
        if status_code == 429 and retry_after is None:
            blocked_for = reset if reset is not None else 0.0
        if remaining is not None and remaining <= 0 and reset is not None:
            blocked_for = max(blocked_for, reset)
        def write(con):
            con.execute("""
                INSERT INTO rate_state(rate_group, blocked_until, limit_value,
                    remaining_value, reset_seconds, updated_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(rate_group) DO UPDATE SET
                    blocked_until=MAX(rate_state.blocked_until, excluded.blocked_until),
                    limit_value=COALESCE(excluded.limit_value, rate_state.limit_value),
                    remaining_value=COALESCE(excluded.remaining_value, rate_state.remaining_value),
                    reset_seconds=COALESCE(excluded.reset_seconds, rate_state.reset_seconds),
                    updated_at=excluded.updated_at
            """, (rate_group, now + max(0.0, blocked_for),
                  values["X-RateLimit-Limit"], values["X-RateLimit-Remaining"],
                  reset, _now_iso()))
        self._write(write)

    def log_event(self, *, work_id: str, attempt: int, method: str, path: str,
                  rate_group: str, status_code: int | None, headers: Any,
                  elapsed_ms: float, error_code: str | None = None,
                  request_id: str | None = None):
        h = headers or {}
        vals = [h.get(name) for name in HEADER_NAMES]
        request_id = request_id or h.get("X-Request-Id") or h.get("x-request-id")
        def write(con):
            con.execute("""
                INSERT INTO request_events(ts,epoch,pid,work_id,attempt,method,path,
                    rate_group,status_code,request_id,retry_after,x_ratelimit_limit,
                    x_ratelimit_remaining,x_ratelimit_reset,elapsed_ms,error_code)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (_now_iso(), time.time(), os.getpid(), work_id, attempt, method,
                  path, rate_group, status_code, request_id, *vals, elapsed_ms, error_code))
        self._write(write)

    def record_response(self, *, work_id: str, attempt: int, method: str, path: str,
                        rate_group: str, status_code: int | None, headers: Any,
                        elapsed_ms: float, error_code: str | None = None,
                        request_id: str | None = None):
        """Atomically persist rate-limit state and its matching request event.

        This replaces two separate SQLite write transactions with one while
        preserving both records and their existing column semantics.
        """
        h = headers or {}
        values = {name: h.get(name) for name in HEADER_NAMES}
        request_id = request_id or h.get("X-Request-Id") or h.get("x-request-id")
        now = time.time()
        retry_after = _retry_after_seconds(values["Retry-After"])
        reset = _float(values["X-RateLimit-Reset"])
        remaining = _float(values["X-RateLimit-Remaining"])
        blocked_for = retry_after if status_code == 429 and retry_after is not None else 0.0
        if status_code == 429 and retry_after is None:
            blocked_for = reset if reset is not None else 0.0
        if remaining is not None and remaining <= 0 and reset is not None:
            blocked_for = max(blocked_for, reset)
        blocked_until = now + max(0.0, blocked_for)
        ts = _now_iso()
        epoch = time.time()

        def write(con):
            con.execute("""
                INSERT INTO rate_state(rate_group, blocked_until, limit_value,
                    remaining_value, reset_seconds, updated_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(rate_group) DO UPDATE SET
                    blocked_until=MAX(rate_state.blocked_until, excluded.blocked_until),
                    limit_value=COALESCE(excluded.limit_value, rate_state.limit_value),
                    remaining_value=COALESCE(excluded.remaining_value, rate_state.remaining_value),
                    reset_seconds=COALESCE(excluded.reset_seconds, rate_state.reset_seconds),
                    updated_at=excluded.updated_at
            """, (rate_group, blocked_until, values["X-RateLimit-Limit"],
                  values["X-RateLimit-Remaining"], reset, ts))
            con.execute("""
                INSERT INTO request_events(ts,epoch,pid,work_id,attempt,method,path,
                    rate_group,status_code,request_id,retry_after,x_ratelimit_limit,
                    x_ratelimit_remaining,x_ratelimit_reset,elapsed_ms,error_code)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (ts, epoch, os.getpid(), work_id, attempt, method, path,
                  rate_group, status_code, request_id, *[values[n] for n in HEADER_NAMES],
                  elapsed_ms, error_code))
        self._write(write)

    def apply_429_cooldown(self, rate_group: str, seconds: float):
        until = time.time() + max(0.0, seconds)
        def write(con):
            con.execute("""
                INSERT INTO rate_state(rate_group, blocked_until, updated_at)
                VALUES (?,?,?)
                ON CONFLICT(rate_group) DO UPDATE SET
                    blocked_until=MAX(rate_state.blocked_until, excluded.blocked_until),
                    updated_at=excluded.updated_at
            """, (rate_group, until, _now_iso()))
        self._write(write)

def new_work_id() -> str:
    return uuid.uuid4().hex[:12]
