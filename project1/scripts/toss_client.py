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
        # Safe, in-memory diagnostics. Never records credentials or response bodies.
        self.request_metrics: list[dict[str, Any]] = []
        self.token_metrics: list[dict[str, Any]] = []

    def token(self) -> str:
        started = time.perf_counter()
        if self._token and time.monotonic() < self._expires_at - 30:
            self.token_metrics.append({"source": "instance_cache", "total_seconds": time.perf_counter() - started})
            return self._token

        from hashlib import sha256
        client_key = sha256(self.client_id.encode("utf-8")).hexdigest()
        fetch_metrics: dict[str, Any] = {"oauth_request_attempt_count": 0}

        def fetch_token():
            limiter_started = time.perf_counter()
            try:
                waited = self.rate_limiter.acquire("AUTH")
            except Exception:
                fetch_metrics["limiter_call_seconds"] = time.perf_counter() - limiter_started
                raise
            limiter_seconds = time.perf_counter() - limiter_started
            fetch_metrics.update({
                "limiter_wait_seconds": float(waited),
                "limiter_call_seconds": limiter_seconds,
                "oauth_request_attempt_count": 0,
            })
            request_started = time.perf_counter()
            fetch_metrics["oauth_request_attempt_count"] = 1
            try:
                response = self.session.post(
                    BASE_URL + "/oauth2/token",
                    data={"grant_type": "client_credentials", "client_id": self.client_id,
                          "client_secret": self.client_secret},
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    timeout=TIMEOUT,
                )
            except Exception as exc:
                fetch_metrics["http_seconds"] = time.perf_counter() - request_started
                fetch_metrics["error_type"] = type(exc).__name__
                raise
            http_seconds = time.perf_counter() - request_started
            fetch_metrics["http_seconds"] = http_seconds
            fetch_metrics["http_status_code"] = getattr(response, "status_code", None)
            headers = getattr(response, "headers", {}) or {}
            parse_started = time.perf_counter()
            try:
                token_payload = response.json()
            except Exception:
                token_payload = {}
            parse_seconds = time.perf_counter() - parse_started
            err = token_payload.get("error") if isinstance(token_payload, dict) else None
            fetch_metrics["oauth_error_response"] = bool(err)
            log_started = time.perf_counter()
            self.rate_limiter.record_response(
                work_id=self.work_id, attempt=1, method="POST", path="/oauth2/token",
                rate_group="AUTH", status_code=response.status_code, headers=headers,
                elapsed_ms=http_seconds * 1000,
                error_code=err.get("code") if isinstance(err, dict) else None,
                request_id=err.get("requestId") if isinstance(err, dict) else None,
            )
            log_seconds = time.perf_counter() - log_started
            response.raise_for_status()
            token = token_payload.get("access_token") or token_payload.get("token")
            if not token:
                fetch_metrics["oauth_token_missing"] = True
                raise TossAPIError(f"토스 OAuth 응답에 access_token이 없습니다: {list(token_payload)}")
            fetch_metrics.update({
                "response_json_seconds": parse_seconds,
                "rate_state_and_event_write_seconds": log_seconds,
            })
            return str(token), float(token_payload.get("expires_in", 3600))

        refresh_started = time.perf_counter()
        try:
            token, expires_at = self.rate_limiter.get_or_refresh_token(client_key, fetch_token)
        except Exception as exc:
            failure_metric: dict[str, Any] = {
                "source": "oauth_error",
                "total_seconds": time.perf_counter() - refresh_started,
                "error_type": type(exc).__name__,
            }
            if fetch_metrics:
                failure_metric["refresh_fetch"] = dict(fetch_metrics)
            self.token_metrics.append(failure_metric)
            raise
        total = time.perf_counter() - refresh_started
        self._token = token
        self._expires_at = time.monotonic() + max(0.0, expires_at - time.time())
        metric = {"source": "shared_token_store_or_refresh", "total_seconds": total}
        if fetch_metrics:
            metric["refresh_fetch"] = fetch_metrics
            metric["source"] = (
                "oauth_refresh"
                if fetch_metrics.get("oauth_request_attempt_count", 0) > 0
                else "shared_token_store"
            )
        else:
            metric["source"] = "shared_token_store"
        self.token_metrics.append(metric)
        return self._token

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        from toss_rate_limiter import rate_group_for_path
        rate_group = rate_group_for_path(path)
        response = None
        request_metric: dict[str, Any] = {
            "path": path, "rate_group": rate_group, "attempts": 0,
            "request_attempt_count": 0, "retry_count": 0,
            "retries": [], "attempt_details": [], "final_http_status": None,
        }
        request_started = time.perf_counter()
        metric_finalized = False
        phase = "market_rate_limiter"
        pending_retry_index: int | None = None
        pending_retry_started: float | None = None

        def finalize_metric() -> None:
            nonlocal metric_finalized
            if metric_finalized:
                return
            request_metric["retry_count"] = len(request_metric["retries"])
            request_metric["rate_limiter_wait_seconds"] = sum(
                float(item.get("limiter_reported_wait_seconds") or 0.0)
                for item in request_metric["attempt_details"]
            )
            request_metric["http_elapsed_seconds"] = sum(
                float(item.get("http_seconds") or 0.0)
                for item in request_metric["attempt_details"]
            )
            if request_metric["final_http_status"] is None and request_metric["attempt_details"]:
                request_metric["final_http_status"] = request_metric["attempt_details"][-1].get("status_code")
            request_metric["client_total_seconds"] = time.perf_counter() - request_started
            request_metric["total_seconds"] = request_metric["client_total_seconds"]
            self.request_metrics.append(request_metric)
            metric_finalized = True
        try:
            for attempt in range(MAX_429_RETRIES + 1):
                phase = "market_rate_limiter"
                limiter_started = time.perf_counter()
                wait_before = self.rate_limiter.acquire(rate_group)
                limiter_call_seconds = time.perf_counter() - limiter_started
                phase = "oauth"
                token_started = time.perf_counter()
                access_token = self.token()
                token_call_seconds = time.perf_counter() - token_started
                http_started = time.perf_counter()
                if pending_retry_index is not None and pending_retry_started is not None:
                    request_metric["retries"][pending_retry_index]["actual_wait_seconds"] = max(
                        0.0, http_started - pending_retry_started
                    )
                    pending_retry_index = None
                    pending_retry_started = None
                request_metric["request_attempt_count"] += 1
                attempt_detail: dict[str, Any] = {
                    "attempt": attempt + 1,
                    "limiter_reported_wait_seconds": float(wait_before),
                    "limiter_call_seconds": limiter_call_seconds,
                    "token_call_seconds": token_call_seconds,
                    "http_seconds": None,
                    "status_code": None,
                }
                request_metric["attempt_details"].append(attempt_detail)
                request_metric["last_attempt"] = attempt_detail
                phase = "http_request"
                try:
                    response = self.session.get(
                        BASE_URL + path,
                        params=params,
                        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                        timeout=TIMEOUT,
                    )
                except Exception as exc:
                    attempt_detail["http_seconds"] = time.perf_counter() - http_started
                    attempt_detail["error_type"] = type(exc).__name__
                    raise
                http_seconds = time.perf_counter() - http_started
                attempt_detail["http_seconds"] = http_seconds
                attempt_detail["status_code"] = getattr(response, "status_code", None)
                request_metric["final_http_status"] = attempt_detail["status_code"]
                request_metric["attempts"] += 1
                headers = getattr(response, "headers", {}) or {}
                attempt_detail["retry_after_seconds"] = _retry_after_seconds(headers.get("Retry-After"))
                parse_started = time.perf_counter()
                phase = "response_parse_for_status"
                try:
                    payload_for_log = response.json()
                except Exception:
                    payload_for_log = {}
                log_json_seconds = time.perf_counter() - parse_started
                error_code = None
                if isinstance(payload_for_log, dict):
                    err = payload_for_log.get("error")
                    if isinstance(err, dict):
                        error_code = err.get("code")
                record_started = time.perf_counter()
                phase = "limiter_response_recording"
                self.rate_limiter.record_response(
                    work_id=self.work_id, attempt=attempt + 1, method="GET", path=path,
                    rate_group=rate_group, status_code=response.status_code,
                    headers=headers, elapsed_ms=http_seconds * 1000, error_code=error_code,
                    request_id=(payload_for_log.get("error", {}).get("requestId")
                                if isinstance(payload_for_log, dict)
                                and isinstance(payload_for_log.get("error"), dict) else None)
                )
                attempt_detail.update({
                    "response_json_for_status_seconds": log_json_seconds,
                    "record_response_seconds": time.perf_counter() - record_started,
                    "sqlite_write_transactions": 1,
                })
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
                retry_started = time.perf_counter()
                phase = "rate_limit_cooldown"
                self.rate_limiter.apply_429_cooldown(rate_group, wait_seconds)
                cooldown_write_seconds = time.perf_counter() - retry_started
                request_metric["retries"].append({
                    "wait_seconds": wait_seconds,
                    "cooldown_write_seconds": cooldown_write_seconds,
                    "actual_wait_seconds": None,
                })
                pending_retry_index = len(request_metric["retries"]) - 1
                pending_retry_started = retry_started
                print(
                    f"[TOSS-RETRY] HTTP 429 group={rate_group} path={path} "
                    f"work_id={self.work_id} pid={os.getpid()} attempt={attempt + 1}/"
                    f"{MAX_429_RETRIES} wait={wait_seconds:.2f}s "
                    f"limiter_wait={wait_before:.2f}s",
                    flush=True,
                )
        except Exception as exc:
            request_metric["failure_phase"] = phase
            request_metric["error_type"] = type(exc).__name__
            exc_response = getattr(exc, "response", None)
            exc_status = getattr(exc_response, "status_code", None)
            if request_metric["final_http_status"] is None and exc_status is not None:
                request_metric["final_http_status"] = exc_status
            finalize_metric()
            raise
        if response is None:
            request_metric["failure_phase"] = "http_response"
            request_metric["error_type"] = "missing_response"
            finalize_metric()
            raise TossAPIError(f"토스 API 응답이 없습니다: {path}")
        if not response.ok:
            try:
                detail = response.json()
            except Exception:
                detail = response.text[:1200]
            request_metric["failure_phase"] = "http_status"
            request_metric["error_type"] = "HTTPStatusError"
            finalize_metric()
            raise TossAPIError(
                f"토스 API HTTP {response.status_code} {path} "
                f"params={params or {}} 응답={detail}"
            )
        final_parse_started = time.perf_counter()
        try:
            payload = response.json()
        except Exception as exc:
            request_metric["final_response_json_seconds"] = time.perf_counter() - final_parse_started
            request_metric["failure_phase"] = "response_json"
            request_metric["error_type"] = type(exc).__name__
            finalize_metric()
            raise TossAPIError(f"토스 API JSON 파싱 실패: {path}: {exc}") from exc
        request_metric["final_response_json_seconds"] = time.perf_counter() - final_parse_started
        if not isinstance(payload, dict):
            request_metric["failure_phase"] = "response_validation"
            request_metric["error_type"] = "InvalidResponseType"
            finalize_metric()
            raise TossAPIError(f"토스 응답이 객체가 아닙니다: {path}")
        finalize_metric()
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
