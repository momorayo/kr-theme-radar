from __future__ import annotations
import os, time, random, json
from typing import Any
from pathlib import Path
from urllib.parse import quote
import requests

BASE_URL = os.getenv("TOSS_API_BASE_URL", "https://openapi.tossinvest.com").rstrip("/")
TIMEOUT = (5, 20)
MAX_429_RETRIES = 4
BASE_429_WAIT_SECONDS = 1.5
MAX_429_WAIT_SECONDS = 30.0

class TossAPIError(RuntimeError):
    pass

def _load_project_env():
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value

def _retry_after_seconds(value: str | None) -> float | None:
    if not value is None:
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            from email.utils import parsedate_to_datetime
            from datetime import datetime, timezone
            try:
                dt = parsedate_to_datetime(value)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
            except Exception:
                pass
    return None

class TossClient:
    """Toss API client with SQLite-backed cross-process request coordination."""
    def __init__(self, client_id: str | None = None, client_secret: str | None = None,
                 session: requests.Session | None = None, work_id: str | None = None):
        _load_project_env()
        self.client_id = (client_id or os.getenv("TOSS_CLIENT_ID", "")).strip()
        self.client_secret = (client_secret or os.getenv("TOSS_CLIENT_SECRET", "")).strip()
        if not self.client_id or not self.client_secret:
            raise TossAPIError("TOSS_CLIENT_ID와 TOSS_CLIENT_SECRET을 환경변수로 설정하세요.")
        self.session = session or requests.Session()
        self._token = None
        self._expires_at = 0.0
        from toss_rate_limiter import SharedRateLimiter, new_work_id
        project_root = Path(__file__).resolve().parents[2]
        db_path = os.getenv("TOSS_RATE_LIMIT_DB", str(project_root / "data" / "runtime" / "toss_rate_limit.sqlite3"))
        self.rate_limiter = SharedRateLimiter(db_path)
        self.work_id = work_id or new_work_id()

    def token(self) -> str:
        if self._token and time.monotonic() < self._expires_at - 30:
            return self._token

        from hashlib import sha256
        client_key = sha256(self.client_id.encode("utf-8")).hexdigest()

        def fetch_token():
            waited = self.rate_limiter.acquire("AUTH")
            started = time.perf_counter()
            response = self.session.post(
                BASE_URL + "/oauth2/token",
                data={"grant_type": "client_credentials", "client_id": self.client_id,
                      "client_secret": self.client_secret},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=TIMEOUT,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            headers = getattr(response, "headers", {}) or {}
            self.rate_limiter.observe("AUTH", headers, response.status_code)
            try:
                token_payload = response.json()
            except Exception:
                token_payload = {}
            err = token_payload.get("error") if isinstance(token_payload, dict) else None
            self.rate_limiter.log_event(
                work_id=self.work_id, attempt=1, method="POST", path="/oauth2/token",
                rate_group="AUTH", status_code=response.status_code, headers=headers,
                elapsed_ms=elapsed_ms,
                error_code=err.get("code") if isinstance(err, dict) else None,
                request_id=err.get("requestId") if isinstance(err, dict) else None,
            )
            response.raise_for_status()
            payload = response.json()
            token = payload.get("access_token") or payload.get("token")
            if not token:
                raise TossAPIError(f"토스 OAuth 응답에 access_token이 없습니다: {list(payload)}")
            return str(token), float(payload.get("expires_in", 3600))

        token, expires_at = self.rate_limiter.get_or_refresh_token(client_key, fetch_token)
        self._token = token
        self._expires_at = time.monotonic() + max(0.0, expires_at - time.time())
        return self._token

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        from toss_rate_limiter import rate_group_for_path
        rate_group = rate_group_for_path(path)
        response = None
        for attempt in range(MAX_429_RETRIES + 1):
            wait_before = self.rate_limiter.acquire(rate_group)
            started = time.perf_counter()
            response = self.session.get(
                BASE_URL + path,
                params=params,
                headers={"Authorization": f"Bearer {self.token()}", "Accept": "application/json"},
                timeout=TIMEOUT,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            headers = getattr(response, "headers", {}) or {}
            try:
                payload_for_log = response.json()
            except Exception:
                payload_for_log = {}
            error_code = None
            if isinstance(payload_for_log, dict):
                err = payload_for_log.get("error")
                if isinstance(err, dict):
                    error_code = err.get("code")
            self.rate_limiter.observe(rate_group, headers, response.status_code)
            self.rate_limiter.log_event(
                work_id=self.work_id, attempt=attempt + 1, method="GET", path=path,
                rate_group=rate_group, status_code=response.status_code,
                headers=headers, elapsed_ms=elapsed_ms, error_code=error_code,
                request_id=(payload_for_log.get("error", {}).get("requestId")
                            if isinstance(payload_for_log, dict)
                            and isinstance(payload_for_log.get("error"), dict) else None)
            )
            if response.status_code != 429 or attempt >= MAX_429_RETRIES:
                break
            retry_after_header = headers.get("Retry-After")
            retry_after = _retry_after_seconds(retry_after_header)
            if retry_after is None:
                reset = headers.get("X-RateLimit-Reset")
                try:
                    retry_after = max(0.0, float(reset)) if reset is not None else None
                except (TypeError, ValueError):
                    retry_after = None
            if retry_after is None:
                retry_after = min(BASE_429_WAIT_SECONDS * (2 ** attempt), MAX_429_WAIT_SECONDS)
            retry_after = min(max(retry_after, 0.5), MAX_429_WAIT_SECONDS)
            jitter = random.uniform(0, min(0.5, retry_after * 0.2))
            wait_seconds = retry_after + jitter
            self.rate_limiter.apply_429_cooldown(rate_group, wait_seconds)
            print(
                f"[TOSS-RETRY] HTTP 429 group={rate_group} path={path} "
                f"work_id={self.work_id} pid={os.getpid()} attempt={attempt + 1}/"
                f"{MAX_429_RETRIES} wait={wait_seconds:.2f}s "
                f"limiter_wait={wait_before:.2f}s",
                flush=True,
            )
        if response is None:
            raise TossAPIError(f"토스 API 응답이 없습니다: {path}")
        if not response.ok:
            try:
                detail = response.json()
            except Exception:
                detail = response.text[:1200]
            raise TossAPIError(
                f"토스 API HTTP {response.status_code} {path} "
                f"params={params or {}} 응답={detail}"
            )
        try:
            payload = response.json()
        except Exception as exc:
            raise TossAPIError(f"토스 API JSON 파싱 실패: {path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise TossAPIError(f"토스 응답이 객체가 아닙니다: {path}")
        return payload

    def sectors(self) -> dict[str, Any]:
        return self.get("/api/v1/sectors")

    def sector_stocks(self, sector_id: str, market_country: str = "KR") -> dict[str, Any]:
        return self.get(f"/api/v1/sectors/{quote(str(sector_id), safe='')}/stocks",
                        {"marketCountry": market_country})

    def prices(self, symbols: list[str]) -> dict[str, Any]:
        if not symbols:
            return {}
        if len(symbols) > 200:
            raise ValueError("토스 prices API는 요청당 최대 200종목으로 분할해야 합니다.")
        return self.get("/api/v1/prices", {"symbols": ",".join(symbols)})
