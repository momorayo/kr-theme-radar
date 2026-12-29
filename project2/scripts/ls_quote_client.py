from __future__ import annotations

"""LS Securities OpenAPI KRX quote adapter for P2."""
import os
import re
from pathlib import Path
from urllib.parse import urlparse
import threading
import time
from datetime import datetime
from typing import Any, Callable

import requests

def _load_project_env(env_path: Path | None = None) -> Path | None:
    """Load simple KEY=VALUE entries from the repository .env without overriding OS env."""
    candidates = ([env_path] if env_path is not None else [
        Path(__file__).resolve().parents[2] / ".env",  # repository root
        Path(__file__).resolve().parents[1] / ".env",  # project2 root (fallback)
    ])
    for candidate in candidates:
        if candidate is None or not candidate.is_file():
            continue
        try:
            lines = candidate.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            continue
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"\"", "'"}:
                value = value[1:-1]
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
            os.environ.setdefault(key, value)
        return candidate
    return None


ENV_FILE_LOADED = _load_project_env()
REST_HOST = os.getenv("LS_API_HOST", "https://openapi.ls-sec.co.kr:8080").rstrip("/")
TOKEN_PATH = "/oauth2/token"
MARKET_PATH = "/stock/market-data"
BATCH_SIZE = 50
MIN_REQUEST_INTERVAL_SECONDS = 0.2  # t8407: 5 requests/sec


class LSAuthenticationError(RuntimeError):
    pass


class RequestSpacingLimiter:
    def __init__(self, min_interval_seconds: float = MIN_REQUEST_INTERVAL_SECONDS):
        self.interval = max(0.0, float(min_interval_seconds))
        self._lock = threading.Lock()
        self._last: float | None = None

    def acquire(self) -> float:
        with self._lock:
            now = time.monotonic()
            wait = max(0.0, self.interval - (now - self._last)) if self._last is not None else 0.0
            if wait:
                time.sleep(wait)
            self._last = time.monotonic()
            return wait


_LIMITER = RequestSpacingLimiter()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


class LSQuoteClient:
    """Uses t8407 KRX batch quotes; max 50 symbols/request, 5 req/sec."""

    def __init__(self, *, session=None, token_provider: Callable[[], str] | None = None,
                 rate_limiter: RequestSpacingLimiter | None = None, timeout_seconds: float = 20.0):
        self.session = session or requests.Session()
        self._owns_session = session is None
        self.timeout_seconds = timeout_seconds
        self.rest_host = os.getenv("LS_API_HOST", "https://openapi.ls-sec.co.kr:8080").strip().rstrip("/")
        parsed_host = urlparse(self.rest_host)
        if parsed_host.scheme not in {"http", "https"} or not parsed_host.netloc:
            raise ValueError("LS_API_HOST must be an absolute HTTP(S) URL")
        self.rate_limiter = rate_limiter or _LIMITER
        self.request_count = 0
        self.request_attempt_count = 0
        self.retry_count = 0
        self.rate_limiter_wait_seconds = 0.0
        self.request_metrics: list[dict[str, Any]] = []
        try:
            self._token = token_provider() if token_provider else self._issue_token()
        except Exception as exc:
            if self._owns_session:
                self.session.close()
            detail = self._safe_error_detail(exc)
            raise LSAuthenticationError(f"LS OAuth token acquisition failed: {detail}") from None
        if not self._token:
            raise LSAuthenticationError("LS OAuth returned an empty access token")

    def _safe_error_detail(self, exc: Exception) -> str:
        """Return actionable HTTP/network diagnostics without exposing credentials."""
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        parts = [type(exc).__name__]
        if status is not None:
            parts.append(f"HTTP {status}")
        body = getattr(response, "text", "") if response is not None else ""
        if body:
            appkey = os.getenv("LS_APP_KEY", "").strip()
            secret = os.getenv("LS_APP_SECRET", "").strip()
            safe_body = str(body)
            for sensitive in (appkey, secret):
                if sensitive:
                    safe_body = safe_body.replace(sensitive, "[REDACTED]")
            safe_body = re.sub(r'(?i)(access_token|refresh_token|appsecretkey|appkey)(\s*[=:]\s*|"\s*:\s*")[^,\s"}]+', r'\1\2[REDACTED]', safe_body)
            parts.append(f"response={safe_body[:500]}")
        elif str(exc):
            message = str(exc)
            for sensitive in (os.getenv("LS_APP_KEY", "").strip(), os.getenv("LS_APP_SECRET", "").strip()):
                if sensitive:
                    message = message.replace(sensitive, "[REDACTED]")
            parts.append(message[:300])
        return "; ".join(parts)

    def _issue_token(self) -> str:
        appkey = os.getenv("LS_APP_KEY", "").strip()
        secret = os.getenv("LS_APP_SECRET", "").strip()
        if not appkey or not secret:
            raise LSAuthenticationError("LS_APP_KEY and LS_APP_SECRET environment variables are required")
        response = self.session.post(
            self.rest_host + TOKEN_PATH,
            headers={"content-type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "appkey": appkey,
                  "appsecretkey": secret, "scope": "oob"},
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        body = response.json()
        token = body.get("access_token") if isinstance(body, dict) else None
        if not token:
            raise LSAuthenticationError("LS OAuth response did not contain access_token")
        return str(token)

    def close(self) -> None:
        if self._owns_session:
            self.session.close()

    def _t8407(self, symbols: list[str]) -> list[dict[str, Any]]:
        self.rate_limiter_wait_seconds += self.rate_limiter.acquire()
        self.request_attempt_count += 1
        started = time.perf_counter()
        response = self.session.post(
            self.rest_host + MARKET_PATH,
            headers={"content-type": "application/json; charset=UTF-8",
                     "authorization": f"Bearer {self._token}", "tr_cd": "t8407",
                     "tr_cont": "N", "tr_cont_key": ""},
            json={"t8407InBlock": {"nrec": len(symbols), "shcode": "".join(symbols)}},
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise RuntimeError("LS t8407 response is not an object")
        rows = body.get("t8407OutBlock1")
        if not isinstance(rows, list):
            raise RuntimeError("LS t8407 response missing t8407OutBlock1")
        self.request_count += 1
        self.request_metrics.append({"tr_cd": "t8407", "symbols": len(symbols),
                                     "elapsed_ms": round((time.perf_counter()-started)*1000, 2)})
        return rows

    def prices(self, symbols: list[str]) -> dict[str, list[dict[str, Any]]]:
        unique = list(dict.fromkeys(str(s).strip().upper() for s in symbols))
        rows: list[dict[str, Any]] = []
        for symbol in unique:
            if not re.fullmatch(r"[0-9A-Z]{6}", symbol):
                rows.append({"stk_cd": symbol, "_error_category": "invalid_krx_symbol"})
        valid = [s for s in unique if re.fullmatch(r"[0-9A-Z]{6}", s)]
        for offset in range(0, len(valid), BATCH_SIZE):
            batch = valid[offset:offset+BATCH_SIZE]
            returned = self._t8407(batch)
            for item in returned:
                code = str(item.get("shcode") or "").strip().upper()
                if not code:
                    continue
                price = _num(item.get("price"))
                previous_close = _num(item.get("jnilclose"))
                current_price = abs(price) if price is not None else None
                pct = (
                    (current_price - previous_close) / previous_close * 100.0
                    if current_price is not None and previous_close is not None and previous_close > 0
                    else None
                )
                rows.append({
                    "stk_cd": code, "stk_nm": str(item.get("hname") or ""),
                    "cur_prc": current_price,
                    "cur_prc_raw": item.get("price"),
                    "previous_close": previous_close,
                    "changePct": pct,
                    "change_pct_source": "ls_t8407_jnilclose" if pct is not None else None,
                    "source_timestamp": None, "received_at": _now_iso(),
                    "base_pric": previous_close, "flu_rt": pct,
                    "http_status": 200, "return_code": "0", "_error_category": None,
                })
        return {"result": rows}


__all__ = ["LSAuthenticationError", "LSQuoteClient", "RequestSpacingLimiter", "BATCH_SIZE"]
