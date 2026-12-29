from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests


ROOT = Path(__file__).resolve().parents[2]
RUN_ID = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
OUT_DIR = Path(__file__).resolve().parent / f"kis_speed_test_{RUN_ID}"
MASTER_PATH = ROOT / "data" / "processed" / "toss" / "toss_theme_members_active.csv"
TARGET_DATE = "20261221"
KIS_PATH = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
KIS_TR_ID = "FHKST03010100"
KIWOOM_PATH = "/api/dostk/chart"
KIWOOM_API_ID = "ka11081"  # regular-session daily chart
KIWOOM_APP_KEY_PATH = ROOT / "kiwoom_appkey.txt"
KIWOOM_SECRET_PATH = ROOT / "kiwoom_secretkey.txt"
KIWOOM_FALLBACK_APP_KEY_PATH = ROOT / "30279526_appkey.txt"
KIWOOM_FALLBACK_SECRET_PATH = ROOT / "30279526_secretkey.txt"
KIS_MIN_INTERVAL = 0.20  # conservative starting interval; reduce only after controlled validation
KIWOOM_MIN_INTERVAL = 0.50  # conservative pacing: 2 requests/sec after observed HTTP 429
CHECKPOINT_EVERY = 50
TIMEOUT = (10, 30)

CSV_FIELDS = [
    "provider", "symbol", "name", "target_date", "response_date", "status",
    "http_status", "api_code", "api_message_safe", "error_type",
    "request_elapsed_ms", "wait_elapsed_ms", "cycle_elapsed_ms",
    "post_response_processing_ms", "open", "high", "low", "close", "volume",
    "trade_value_raw", "trade_value_unit", "trade_value_krw",
    "valid_close", "valid_ohlc", "attempted",
]

_LOG_LOCK = threading.Lock()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def read_dotenv() -> dict[str, str]:
    values: dict[str, str] = {}
    path = ROOT / ".env"
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def setting(name: str, dotenv: dict[str, str], default: str = "") -> str:
    return os.getenv(name, "").strip() or dotenv.get(name, "").strip() or default


def _read_first_nonempty(paths: list[Path]) -> str:
    for path in paths:
        if path.is_file():
            value = path.read_text(encoding="utf-8-sig").strip()
            if value:
                return value
    raise FileNotFoundError("Kiwoom credential file unavailable")


def load_kiwoom_credentials() -> tuple[str, str, str]:
    app_key = _read_first_nonempty([KIWOOM_APP_KEY_PATH, KIWOOM_FALLBACK_APP_KEY_PATH])
    secret = _read_first_nonempty([KIWOOM_SECRET_PATH, KIWOOM_FALLBACK_SECRET_PATH])
    return app_key, secret, "project_root_key_files"


def load_universe() -> tuple[list[dict[str, str]], str, dict[str, int]]:
    if not MASTER_PATH.is_file():
        raise FileNotFoundError("P1 active master not found")
    first_names: dict[str, str] = {}
    raw_unique: set[str] = set()
    row_count = 0
    with MASTER_PATH.open("r", encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            row_count += 1
            code = str(row.get("stk_cd") or "").strip()
            raw_unique.add(code)
            if re.fullmatch(r"\d{6}", code):
                first_names.setdefault(code, str(row.get("stk_nm") or "").strip())
    codes = sorted(first_names)
    canonical = json.dumps(codes, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    stats = {
        "master_rows": row_count,
        "unique_nonempty_raw_codes": len(raw_unique - {""}),
        "unique_six_digit_numeric_codes": len(codes),
        "excluded_non_six_digit_or_blank_unique_codes": len(raw_unique) - len(codes),
    }
    return ([{"symbol": code, "name": first_names[code]} for code in codes], digest, stats)


def safe_text(value: Any, secrets: list[str]) -> str | None:
    if value is None:
        return None
    text = str(value)[:240]
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", text)
    text = re.sub(
        r"(?i)(appkey|appsecret|secretkey|access_token|token)\s*[:=]\s*[^,\s}]+",
        r"\1=[REDACTED]", text,
    )
    return text


def safe_code(value: Any) -> str | int | None:
    if value is None or isinstance(value, (int, bool)):
        return value
    text = str(value)
    return text[:80] if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", text) else None


def number(
    value: Any,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> int | float | None:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value).strip().replace(",", ""))
        if not parsed.is_finite():
            return None
        # Never turn a negative API value into a plausible positive market value.
        if positive and parsed <= 0:
            return None
        if nonnegative and parsed < 0:
            return None
        if parsed == parsed.to_integral_value():
            return int(parsed)
        return float(parsed)
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _base_row(provider: str, item: dict[str, str]) -> dict[str, Any]:
    return {
        "provider": provider,
        "symbol": item["symbol"],
        "name": item["name"],
        "target_date": TARGET_DATE,
        "response_date": None,
        "status": "NOT_ATTEMPTED",
        "http_status": None,
        "api_code": None,
        "api_message_safe": None,
        "error_type": None,
        "request_elapsed_ms": None,
        "wait_elapsed_ms": None,
        "cycle_elapsed_ms": None,
        "post_response_processing_ms": None,
        "open": None,
        "high": None,
        "low": None,
        "close": None,
        "volume": None,
        "trade_value_raw": None,
        "trade_value_unit": None,
        "trade_value_krw": None,
        "valid_close": False,
        "valid_ohlc": False,
        "attempted": False,
    }


def _valid_ohlc(open_value, high_value, low_value, close_value) -> bool:
    if any(value is None for value in (open_value, high_value, low_value, close_value)):
        return False
    return (
        low_value <= min(open_value, close_value)
        and high_value >= max(open_value, close_value)
        and low_value <= high_value
    )


def _normalize_bar(
    provider: str,
    item: dict[str, str],
    raw: dict[str, Any],
    response_date: str | None,
    *,
    http_status: int | None,
    api_code: Any,
    api_message: Any,
    elapsed_ms: float,
    secrets: list[str],
    trade_value_field: str,
    trade_value_unit: str,
) -> dict[str, Any]:
    row = _base_row(provider, item)
    open_value = number(raw.get("open"), positive=True)
    high_value = number(raw.get("high"), positive=True)
    low_value = number(raw.get("low"), positive=True)
    close_value = number(raw.get("close"), positive=True)
    volume_value = number(raw.get("volume"), nonnegative=True)
    trade_raw = raw.get("trade_value")
    trade_value = number(trade_raw, nonnegative=True)
    row.update({
        "response_date": response_date,
        "http_status": http_status,
        "api_code": safe_code(api_code),
        "api_message_safe": safe_text(api_message, secrets),
        "request_elapsed_ms": round(float(elapsed_ms), 3),
        "open": open_value,
        "high": high_value,
        "low": low_value,
        "close": close_value,
        "volume": volume_value,
        "trade_value_raw": trade_value,
        "trade_value_unit": trade_value_unit,
        "trade_value_krw": (
            int(trade_value * 1_000_000)
            if trade_value is not None and trade_value_unit == "KRW_MILLION"
            else trade_value
        ),
        "valid_close": close_value is not None and response_date == TARGET_DATE,
        "valid_ohlc": (
            response_date == TARGET_DATE
            and _valid_ohlc(open_value, high_value, low_value, close_value)
        ),
        "attempted": True,
    })
    if response_date != TARGET_DATE:
        row["status"] = "NO_BAR_FOR_TARGET_DATE"
    elif close_value is None:
        row["status"] = "INVALID_OR_MISSING_CLOSE"
    elif volume_value == 0 and row["valid_ohlc"]:
        row["status"] = "ZERO_VOLUME_BAR_HALT_UNVERIFIED"
    elif volume_value == 0:
        row["status"] = "ZERO_VOLUME_BAR_INVALID_OHLC"
    elif row["valid_ohlc"]:
        row["status"] = "OK"
    else:
        row["status"] = "PARTIAL_OR_INVALID_OHLC"
    return row


def load_checkpoint(path: Path, provider: str, universe_hash: str, items: list[dict[str, str]]) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (
                data.get("provider") == provider
                and data.get("target_date") == TARGET_DATE
                and data.get("universe_sha256") == universe_hash
                and isinstance(data.get("rows"), list)
            ):
                by_symbol = {row.get("symbol"): row for row in data["rows"] if row.get("symbol")}
                rows = [by_symbol.get(item["symbol"], _base_row(provider, item)) for item in items]
                data["rows"] = rows
                return data
        except (OSError, ValueError, TypeError):
            pass
    return {
        "schema_version": 1,
        "provider": provider,
        "target_date": TARGET_DATE,
        "universe_sha256": universe_hash,
        "request_count": 0,
        "retry_count": 0,
        "elapsed_seconds_total": 0.0,
        "rows": [_base_row(provider, item) for item in items],
        "run_started_at": None,
        "run_finished_at": None,
        "authentication": None,
    }


def save_provider_result(path: Path, data: dict[str, Any]) -> None:
    data["summary"] = summarize_provider(data)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    csv_path = path.with_suffix(".csv")
    temp_csv = csv_path.with_suffix(".csv.tmp")
    with temp_csv.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data["rows"])
    temp_csv.replace(csv_path)


def summarize_provider(data: dict[str, Any]) -> dict[str, Any]:
    rows = data["rows"]
    total = len(rows)
    valid_close = sum(bool(row.get("valid_close")) for row in rows)
    valid_ohlc = sum(bool(row.get("valid_ohlc")) for row in rows)
    volume_count = sum(row.get("volume") is not None for row in rows)
    trade_value_count = sum(row.get("trade_value_krw") is not None for row in rows)
    zero_volume = sum(row.get("status") == "ZERO_VOLUME_BAR_HALT_UNVERIFIED" for row in rows)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.get("status", "UNKNOWN")] = counts.get(row.get("status", "UNKNOWN"), 0) + 1
    elapsed = float(data.get("elapsed_seconds_total", 0.0) or 0.0)
    return {
        "target_symbol_count": total,
        "request_count": int(data.get("request_count", 0)),
        "retry_count": int(data.get("retry_count", 0)),
        "valid_close_count": valid_close,
        "close_capture_pct": round(valid_close / total * 100, 4) if total else None,
        "valid_ohlc_count": valid_ohlc,
        "open_availability_count": sum(row.get("open") is not None for row in rows),
        "high_availability_count": sum(row.get("high") is not None for row in rows),
        "low_availability_count": sum(row.get("low") is not None for row in rows),
        "volume_availability_count": volume_count,
        "trade_value_availability_count": trade_value_count,
        "zero_volume_bar_count_halt_unverified": zero_volume,
        "status_counts": counts,
        "elapsed_seconds_total": round(elapsed, 3),
        "valid_close_symbols_per_second": round(valid_close / elapsed, 4) if elapsed > 0 else None,
        "all_records_accounted_for": sum(counts.values()) == total,
        "exchange_scope": data.get("exchange_scope"),
    }


def mark_unattempted(data: dict[str, Any], status: str) -> None:
    for row in data["rows"]:
        if not row.get("attempted"):
            row["status"] = status


def log_line(text: str) -> None:
    line = f"{now_iso()} {text}"
    with _LOG_LOCK:
        print(line, flush=True)
        with (OUT_DIR / f"benchmark_{RUN_ID}.log").open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")


def _attempted_count(data: dict[str, Any]) -> int:
    return sum(bool(row.get("attempted")) for row in data["rows"])


def _is_rate_limited(status_code: int | None, api_code: Any, message: Any) -> bool:
    if status_code == 429:
        return True
    text = f"{api_code or ''} {message or ''}".lower()
    return any(part in text for part in ("egw00201", "rate limit", "too many", "초당", "호출 제한", "과도한 호출"))


def _kis_response_diagnostic(response, body, secrets: list[str]) -> dict[str, Any]:
    """Keep only useful, sanitized KIS error-response details; never store request headers."""
    headers = getattr(response, "headers", {}) or {}
    raw_text = getattr(response, "text", None)
    return {
        "http_status": int(response.status_code),
        "reason": safe_text(getattr(response, "reason", None), secrets),
        "content_type": safe_text(headers.get("Content-Type"), secrets),
        "retry_after": safe_text(headers.get("Retry-After"), secrets),
        "rt_cd": safe_code(body.get("rt_cd")) if isinstance(body, dict) else None,
        "msg_cd": safe_code(body.get("msg_cd")) if isinstance(body, dict) else None,
        "msg1": safe_text(body.get("msg1"), secrets) if isinstance(body, dict) else None,
        "response_text_safe": safe_text(raw_text, secrets)[:1500] if raw_text else None,
    }


def _record_unavailable(data, item, status, *, http_status=None, api_code=None, api_message=None, error_type=None, elapsed_ms=None, response_diagnostic=None):
    row = _base_row(data["provider"], item)
    row.update({
        "status": status,
        "http_status": http_status,
        "api_code": safe_code(api_code),
        "api_message_safe": api_message,
        "error_type": error_type,
        "request_elapsed_ms": round(elapsed_ms, 3) if elapsed_ms is not None else None,
        "attempted": True,
    })
    if response_diagnostic is not None:
        row["response_diagnostic"] = response_diagnostic
    return row


def fetch_kis(items: list[dict[str, str]], universe_hash: str, dotenv: dict[str, str]) -> dict[str, Any]:
    path = OUT_DIR / f"kis_close_20261221_{RUN_ID}.json"
    data = load_checkpoint(path, "KIS", universe_hash, items)
    data["exchange_scope"] = "KIS daily chart; no explicit exchange selector in request; compared against Kiwoom KRX regular-session chart"
    base_url = setting("KIS_BASE_URL", dotenv, "https://openapi.koreainvestment.com:9443").rstrip("/")
    app_key = setting("KIS_APP_KEY", dotenv)
    app_secret = setting("KIS_APP_SECRET", dotenv)
    data["base_host"] = urlparse(base_url).hostname
    data["request_method"] = "GET"
    data["endpoint"] = KIS_PATH
    data["tr_id"] = KIS_TR_ID
    data["adjusted_price_flag"] = "1 (original/unadjusted price)"
    if not app_key or not app_secret:
        data["authentication"] = {"success": False, "error": "required_credentials_missing", "http_status": None}
        mark_unattempted(data, "NOT_ATTEMPTED_AUTH_FAILED")
        save_provider_result(path, data)
        log_line("KIS auth skipped: required credential setting missing")
        return data

    session = requests.Session()
    auth_started = time.perf_counter()
    try:
        auth_response = session.post(
            base_url + "/oauth2/tokenP",
            headers={"content-type": "application/json; charset=utf-8"},
            json={"grant_type": "client_credentials", "appkey": app_key, "appsecret": app_secret},
            timeout=TIMEOUT,
        )
        auth_status = int(auth_response.status_code)
        try:
            auth_body = auth_response.json()
        except Exception:
            auth_body = {}
        auth_code = auth_body.get("error_code") or auth_body.get("rt_cd")
        token = auth_body.get("access_token") if isinstance(auth_body, dict) else None
        auth_ok = 200 <= auth_status < 300 and isinstance(token, str) and bool(token.strip())
        auth_info = {
            "success": auth_ok,
            "http_status": auth_status,
            "api_code": safe_code(auth_code),
            "error_type": None if auth_ok else "token_not_returned_or_http_error",
            "elapsed_ms": round((time.perf_counter() - auth_started) * 1000, 3),
            "token_saved": False,
        }
    except Exception as exc:
        token = None
        auth_ok = False
        auth_info = {
            "success": False,
            "http_status": None,
            "api_code": None,
            "error_type": type(exc).__name__,
            "elapsed_ms": round((time.perf_counter() - auth_started) * 1000, 3),
            "token_saved": False,
        }
    data["authentication"] = auth_info
    if not auth_ok:
        mark_unattempted(data, "NOT_ATTEMPTED_AUTH_FAILED")
        data["run_finished_at"] = now_iso()
        save_provider_result(path, data)
        log_line(f"KIS auth failed safely: http={auth_info.get('http_status')} type={auth_info.get('error_type')}")
        session.close()
        return data

    existing = {
        row["symbol"]: row
        for row in data["rows"]
        if row.get("attempted") and row.get("status") != "RATE_LIMITED"
    }
    to_process = [item for item in items if item["symbol"] not in existing]
    item_indexes = {item["symbol"]: index for index, item in enumerate(items)}
    data["run_started_at"] = data.get("run_started_at") or now_iso()
    run_started = time.perf_counter()
    last_started = None
    stop_status = None
    consecutive_network_errors = 0
    timing_diagnostics = {
        "measurement_note": "wait, request/response, post-response processing, checkpoint save, and logging are measured separately",
        "request_timing": [],
        "checkpoint_timing": [],
    }
    data["timing_diagnostics"] = timing_diagnostics
    secret_values = [app_key, app_secret, token]
    log_line(f"KIS collection started: pending={len(to_process)} date={TARGET_DATE} pacing={KIS_MIN_INTERVAL:.2f}s")
    try:
        for item in to_process:
            cycle_started = time.perf_counter()
            wait_started = time.perf_counter()
            if last_started is not None:
                wait_for = KIS_MIN_INTERVAL - (time.perf_counter() - last_started)
                if wait_for > 0:
                    time.sleep(wait_for)
            wait_elapsed_ms = (time.perf_counter() - wait_started) * 1000
            last_started = time.perf_counter()
            started = time.perf_counter()
            processing_started = None
            query = {
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": item["symbol"],
                "FID_INPUT_DATE_1": TARGET_DATE,
                "FID_INPUT_DATE_2": TARGET_DATE,
                "FID_PERIOD_DIV_CODE": "D",
                "FID_ORG_ADJ_PRC": "1",
            }
            try:
                response = session.get(
                    base_url + KIS_PATH,
                    params=query,
                    headers={
                        "authorization": "Bearer " + token,
                        "appkey": app_key,
                        "appsecret": app_secret,
                        "tr_id": KIS_TR_ID,
                        "custtype": "P",
                        "accept": "application/json",
                    },
                    timeout=TIMEOUT,
                )
                status = int(response.status_code)
                try:
                    body = response.json()
                except Exception:
                    body = None
                elapsed_ms = (time.perf_counter() - started) * 1000
                processing_started = time.perf_counter()
                code = body.get("rt_cd") if isinstance(body, dict) else None
                msg_code = body.get("msg_cd") if isinstance(body, dict) else None
                msg = body.get("msg1") if isinstance(body, dict) else None
                response_diagnostic = _kis_response_diagnostic(response, body, secret_values)
                if status in (401, 403):
                    row = _record_unavailable(data, item, "AUTH_FAILED", http_status=status, api_code=msg_code or code, api_message=safe_text(msg, secret_values), elapsed_ms=elapsed_ms, response_diagnostic=response_diagnostic)
                    data["rows"][item_indexes[item["symbol"]]] = row
                    stop_status = "NOT_ATTEMPTED_AFTER_AUTH_FAILURE"
                elif status == 429 or _is_rate_limited(status, msg_code or code, msg):
                    row = _record_unavailable(data, item, "RATE_LIMITED", http_status=status, api_code=msg_code or code, api_message=safe_text(msg, secret_values), elapsed_ms=elapsed_ms, response_diagnostic=response_diagnostic)
                    data["rows"][item_indexes[item["symbol"]]] = row
                    stop_status = "NOT_ATTEMPTED_AFTER_RATE_LIMIT"
                elif not 200 <= status < 300:
                    row = _record_unavailable(data, item, "HTTP_ERROR", http_status=status, api_code=msg_code or code, api_message=safe_text(msg, secret_values), elapsed_ms=elapsed_ms, response_diagnostic=response_diagnostic)
                    data["rows"][items.index(item)] = row
                    consecutive_network_errors = 0
                elif not isinstance(body, dict):
                    data["rows"][item_indexes[item["symbol"]]] = _record_unavailable(data, item, "MALFORMED_RESPONSE", http_status=status, elapsed_ms=elapsed_ms, response_diagnostic=response_diagnostic)
                    consecutive_network_errors = 0
                elif str(code) != "0":
                    safe_msg = safe_text(msg, secret_values)
                    error_status = "TRADING_HALTED_API_MESSAGE" if safe_msg and re.search(r"거래\s*정지|매매\s*정지", safe_msg) else "API_ERROR"
                    data["rows"][item_indexes[item["symbol"]]] = _record_unavailable(data, item, error_status, http_status=status, api_code=msg_code or code, api_message=safe_msg, elapsed_ms=elapsed_ms, response_diagnostic=response_diagnostic)
                    consecutive_network_errors = 0
                else:
                    bars = body.get("output2")
                    bars = bars if isinstance(bars, list) else []
                    bar = next((row for row in bars if str(row.get("stck_bsop_date") or "") == TARGET_DATE), None)
                    if bar is None:
                        row = _record_unavailable(data, item, "NO_BAR_FOR_TARGET_DATE", http_status=status, api_code=code, api_message=safe_text(msg, secret_values), elapsed_ms=elapsed_ms)
                    else:
                        raw = {
                            "open": bar.get("stck_oprc"), "high": bar.get("stck_hgpr"),
                            "low": bar.get("stck_lwpr"), "close": bar.get("stck_clpr"),
                            "volume": bar.get("acml_vol"), "trade_value": bar.get("acml_tr_pbmn"),
                        }
                        row = _normalize_bar("KIS", item, raw, TARGET_DATE, http_status=status,
                                             api_code=code, api_message=msg, elapsed_ms=elapsed_ms,
                                             secrets=secret_values, trade_value_field="acml_tr_pbmn",
                                             trade_value_unit="KRW")
                    data["rows"][item_indexes[item["symbol"]]] = row
                    consecutive_network_errors = 0
            except Exception as exc:
                data["rows"][item_indexes[item["symbol"]]] = _record_unavailable(
                    data, item, "NETWORK_ERROR", error_type=type(exc).__name__,
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                )
                consecutive_network_errors += 1
                if consecutive_network_errors >= 5:
                    stop_status = "NOT_ATTEMPTED_AFTER_CONSECUTIVE_NETWORK_ERRORS"

            processing_elapsed_ms = (
                (time.perf_counter() - processing_started) * 1000
                if processing_started is not None else None
            )
            cycle_elapsed_ms = (time.perf_counter() - cycle_started) * 1000
            timing_row = data["rows"][item_indexes[item["symbol"]]]
            timing_row["wait_elapsed_ms"] = round(wait_elapsed_ms, 3)
            timing_row["cycle_elapsed_ms"] = round(cycle_elapsed_ms, 3)
            timing_row["post_response_processing_ms"] = (
                round(processing_elapsed_ms, 3)
                if processing_elapsed_ms is not None else None
            )
            timing_diagnostics["request_timing"].append({
                "symbol": item["symbol"],
                "wait_elapsed_ms": round(wait_elapsed_ms, 3),
                "request_elapsed_ms": timing_row.get("request_elapsed_ms"),
                "post_response_processing_ms": (
                    round(processing_elapsed_ms, 3)
                    if processing_elapsed_ms is not None else None
                ),
                "cycle_elapsed_ms": round(cycle_elapsed_ms, 3),
            })

            data["request_count"] = int(data.get("request_count", 0)) + 1
            attempted = _attempted_count(data)
            if attempted % CHECKPOINT_EVERY == 0 or attempted == len(items) or stop_status:
                data["elapsed_seconds_total"] = float(data.get("elapsed_seconds_total", 0.0)) + (time.perf_counter() - run_started)
                run_started = time.perf_counter()
                if stop_status:
                    mark_unattempted(data, stop_status)
                checkpoint_started = time.perf_counter()
                save_started = time.perf_counter()
                save_provider_result(path, data)
                save_elapsed_ms = (time.perf_counter() - save_started) * 1000
                summary = data["summary"]
                log_started = time.perf_counter()
                log_line(
                    f"KIS progress: attempted={attempted}/{len(items)} "
                    f"close={summary['valid_close_count']} status={summary['status_counts']}"
                )
                log_elapsed_ms = (time.perf_counter() - log_started) * 1000
                checkpoint_elapsed_ms = (time.perf_counter() - checkpoint_started) * 1000
                timing_diagnostics["checkpoint_timing"].append({
                    "attempted": attempted,
                    "save_elapsed_ms": round(save_elapsed_ms, 3),
                    "log_elapsed_ms": round(log_elapsed_ms, 3),
                    "checkpoint_total_ms": round(checkpoint_elapsed_ms, 3),
                })
                log_line(
                    f"KIS timing checkpoint: attempted={attempted} "
                    f"save_ms={save_elapsed_ms:.3f} log_ms={log_elapsed_ms:.3f} "
                    f"checkpoint_total_ms={checkpoint_elapsed_ms:.3f}"
                )
            if stop_status:
                break
        if stop_status:
            mark_unattempted(data, stop_status)
    finally:
        data["elapsed_seconds_total"] = float(data.get("elapsed_seconds_total", 0.0)) + (time.perf_counter() - run_started)
        data["run_finished_at"] = now_iso()
        request_timings = timing_diagnostics["request_timing"]
        checkpoint_timings = timing_diagnostics["checkpoint_timing"]
        data["timing_diagnostics"]["summary"] = {
            "request_timing_count": len(request_timings),
            "checkpoint_count": len(checkpoint_timings),
            "max_request_elapsed_ms": max(
                (x["request_elapsed_ms"] for x in request_timings if x["request_elapsed_ms"] is not None),
                default=None,
            ),
            "max_wait_elapsed_ms": max(
                (x["wait_elapsed_ms"] for x in request_timings), default=None
            ),
            "max_cycle_elapsed_ms": max(
                (x["cycle_elapsed_ms"] for x in request_timings), default=None
            ),
            "max_post_response_processing_ms": max(
                (x["post_response_processing_ms"] for x in request_timings if x["post_response_processing_ms"] is not None),
                default=None,
            ),
            "max_checkpoint_save_elapsed_ms": max(
                (x["save_elapsed_ms"] for x in checkpoint_timings), default=None
            ),
            "max_checkpoint_total_elapsed_ms": max(
                (x["checkpoint_total_ms"] for x in checkpoint_timings), default=None
            ),
        }
        save_provider_result(path, data)
        session.close()
    log_line(f"KIS collection finished: requests={data['request_count']} close={data['summary']['valid_close_count']}/{len(items)}")
    return data


def _kiwoom_token(base_url: str, app_key: str, secret: str, session: requests.Session) -> tuple[str | None, dict[str, Any]]:
    started = time.perf_counter()
    try:
        response = session.post(
            base_url + "/oauth2/token",
            headers={"Content-Type": "application/json;charset=UTF-8"},
            json={"grant_type": "client_credentials", "appkey": app_key, "secretkey": secret},
            timeout=TIMEOUT,
        )
        status = int(response.status_code)
        try:
            body = response.json()
        except Exception:
            body = {}
        token = body.get("token") if isinstance(body, dict) else None
        code = body.get("return_code") if isinstance(body, dict) else None
        message = body.get("return_msg") if isinstance(body, dict) else None
        ok = 200 <= status < 300 and str(code) == "0" and isinstance(token, str) and bool(token.strip())
        return token if ok else None, {
            "success": ok, "http_status": status, "api_code": safe_code(code),
            "api_message_safe": safe_text(message, [app_key, secret, token or ""]),
            "error_type": None if ok else "token_not_returned_or_http_error",
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "token_saved": False,
        }
    except Exception as exc:
        return None, {
            "success": False, "http_status": None, "api_code": None,
            "api_message_safe": None, "error_type": type(exc).__name__,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "token_saved": False,
        }


def fetch_kiwoom(items: list[dict[str, str]], universe_hash: str) -> dict[str, Any]:
    path = OUT_DIR / f"kiwoom_close_20261221_{RUN_ID}.json"
    data = load_checkpoint(path, "Kiwoom", universe_hash, items)
    data["exchange_scope"] = "KRX regular session (ka11081); bare six-digit KRX symbols"
    data["request_method"] = "POST"
    data["endpoint"] = KIWOOM_PATH
    data["api_id"] = KIWOOM_API_ID
    data["raw_price_mode"] = "upd_stkpc_tp=0 (unadjusted/original price)"
    dotenv = read_dotenv()
    base_url = setting("KIWOOM_API_HOST", dotenv, "https://api.kiwoom.com").rstrip("/")
    data["base_host"] = urlparse(base_url).hostname
    try:
        app_key, secret, credential_source = load_kiwoom_credentials()
    except Exception as exc:
        data["authentication"] = {"success": False, "error_type": type(exc).__name__, "http_status": None, "token_saved": False}
        mark_unattempted(data, "NOT_ATTEMPTED_AUTH_FAILED")
        save_provider_result(path, data)
        log_line("Kiwoom auth skipped: credential file unavailable")
        return data
    data["credential_source"] = credential_source
    session = requests.Session()
    token, auth_info = _kiwoom_token(base_url, app_key, secret, session)
    data["authentication"] = auth_info
    if not token:
        mark_unattempted(data, "NOT_ATTEMPTED_AUTH_FAILED")
        data["run_finished_at"] = now_iso()
        save_provider_result(path, data)
        log_line(f"Kiwoom auth failed safely: http={auth_info.get('http_status')} code={auth_info.get('api_code')} type={auth_info.get('error_type')}")
        session.close()
        return data

    existing = {
        row["symbol"]: row
        for row in data["rows"]
        if row.get("attempted") and row.get("status") != "RATE_LIMITED"
    }
    to_process = [item for item in items if item["symbol"] not in existing]
    item_indexes = {item["symbol"]: index for index, item in enumerate(items)}
    data["run_started_at"] = data.get("run_started_at") or now_iso()
    run_started = time.perf_counter()
    last_started = None
    stop_status = None
    consecutive_network_errors = 0
    timing_diagnostics = {
        "measurement_note": "wait, request/response, post-response processing, checkpoint save, and logging are measured separately",
        "request_timing": [],
        "checkpoint_timing": [],
    }
    data["timing_diagnostics"] = timing_diagnostics
    secret_values = [app_key, secret, token]
    log_line(f"Kiwoom collection started: pending={len(to_process)} date={TARGET_DATE} pacing={KIWOOM_MIN_INTERVAL:.2f}s")
    try:
        for item in to_process:
            if last_started is not None:
                wait_for = KIWOOM_MIN_INTERVAL - (time.perf_counter() - last_started)
                if wait_for > 0:
                    time.sleep(wait_for)
            last_started = time.perf_counter()
            started = time.perf_counter()
            try:
                response = session.post(
                    base_url + KIWOOM_PATH,
                    headers={
                        "authorization": "Bearer " + token,
                        "api-id": KIWOOM_API_ID,
                        "Content-Type": "application/json;charset=UTF-8",
                    },
                    json={"stk_cd": item["symbol"], "base_dt": TARGET_DATE, "upd_stkpc_tp": "0"},
                    timeout=TIMEOUT,
                )
                status = int(response.status_code)
                try:
                    body = response.json()
                except Exception:
                    body = None
                elapsed_ms = (time.perf_counter() - started) * 1000
                code = body.get("return_code") if isinstance(body, dict) else None
                message = body.get("return_msg") if isinstance(body, dict) else None
                if status in (401, 403):
                    row = _record_unavailable(data, item, "AUTH_FAILED", http_status=status, api_code=code, api_message=safe_text(message, secret_values), elapsed_ms=elapsed_ms)
                    stop_status = "NOT_ATTEMPTED_AFTER_AUTH_FAILURE"
                elif status == 429 or _is_rate_limited(status, code, message):
                    row = _record_unavailable(data, item, "RATE_LIMITED", http_status=status, api_code=code, api_message=safe_text(message, secret_values), elapsed_ms=elapsed_ms)
                    stop_status = "NOT_ATTEMPTED_AFTER_RATE_LIMIT"
                elif not 200 <= status < 300:
                    row = _record_unavailable(data, item, "HTTP_ERROR", http_status=status, api_code=code, api_message=safe_text(message, secret_values), elapsed_ms=elapsed_ms)
                    consecutive_network_errors = 0
                elif not isinstance(body, dict):
                    row = _record_unavailable(data, item, "MALFORMED_RESPONSE", http_status=status, elapsed_ms=elapsed_ms)
                    consecutive_network_errors = 0
                elif str(code) != "0":
                    safe_msg = safe_text(message, secret_values)
                    error_status = "TRADING_HALTED_API_MESSAGE" if safe_msg and re.search(r"거래\s*정지|매매\s*정지", safe_msg) else "API_ERROR"
                    row = _record_unavailable(data, item, error_status, http_status=status, api_code=code, api_message=safe_msg, elapsed_ms=elapsed_ms)
                    consecutive_network_errors = 0
                else:
                    bars = body.get("result_list")
                    bars = bars if isinstance(bars, list) else []
                    bar = next((candidate for candidate in bars if str(candidate.get("dt") or "") == TARGET_DATE), None)
                    if bar is None:
                        row = _record_unavailable(data, item, "NO_BAR_FOR_TARGET_DATE", http_status=status, api_code=code, api_message=safe_text(message, secret_values), elapsed_ms=elapsed_ms)
                    else:
                        raw = {
                            "open": bar.get("open_pric"), "high": bar.get("high_pric"),
                            "low": bar.get("low_pric"), "close": bar.get("cur_prc"),
                            "volume": bar.get("trde_qty"), "trade_value": bar.get("trde_prica"),
                        }
                        row = _normalize_bar("Kiwoom", item, raw, TARGET_DATE, http_status=status,
                                             api_code=code, api_message=message, elapsed_ms=elapsed_ms,
                                             secrets=secret_values, trade_value_field="trde_prica",
                                             trade_value_unit="KRW_MILLION")
                    consecutive_network_errors = 0
                row["attempted"] = True
                data["rows"][item_indexes[item["symbol"]]] = row
            except Exception as exc:
                data["rows"][item_indexes[item["symbol"]]] = _record_unavailable(
                    data, item, "NETWORK_ERROR", error_type=type(exc).__name__,
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                )
                consecutive_network_errors += 1
                if consecutive_network_errors >= 5:
                    stop_status = "NOT_ATTEMPTED_AFTER_CONSECUTIVE_NETWORK_ERRORS"

            processing_elapsed_ms = (
                (time.perf_counter() - processing_started) * 1000
                if processing_started is not None else None
            )
            cycle_elapsed_ms = (time.perf_counter() - cycle_started) * 1000
            timing_row = data["rows"][item_indexes[item["symbol"]]]
            timing_row["wait_elapsed_ms"] = round(wait_elapsed_ms, 3)
            timing_row["cycle_elapsed_ms"] = round(cycle_elapsed_ms, 3)
            timing_row["post_response_processing_ms"] = (
                round(processing_elapsed_ms, 3)
                if processing_elapsed_ms is not None else None
            )
            timing_diagnostics["request_timing"].append({
                "symbol": item["symbol"],
                "wait_elapsed_ms": round(wait_elapsed_ms, 3),
                "request_elapsed_ms": timing_row.get("request_elapsed_ms"),
                "post_response_processing_ms": (
                    round(processing_elapsed_ms, 3)
                    if processing_elapsed_ms is not None else None
                ),
                "cycle_elapsed_ms": round(cycle_elapsed_ms, 3),
            })

            data["request_count"] = int(data.get("request_count", 0)) + 1
            attempted = _attempted_count(data)
            if attempted % CHECKPOINT_EVERY == 0 or attempted == len(items) or stop_status:
                data["elapsed_seconds_total"] = float(data.get("elapsed_seconds_total", 0.0)) + (time.perf_counter() - run_started)
                run_started = time.perf_counter()
                if stop_status:
                    mark_unattempted(data, stop_status)
                save_provider_result(path, data)
                log_line(f"Kiwoom progress: attempted={attempted}/{len(items)} close={data['summary']['valid_close_count']} status={data['summary']['status_counts']}")
            if stop_status:
                break
        if stop_status:
            mark_unattempted(data, stop_status)
    finally:
        data["elapsed_seconds_total"] = float(data.get("elapsed_seconds_total", 0.0)) + (time.perf_counter() - run_started)
        data["run_finished_at"] = now_iso()
        request_timings = timing_diagnostics["request_timing"]
        checkpoint_timings = timing_diagnostics["checkpoint_timing"]
        data["timing_diagnostics"]["summary"] = {
            "request_timing_count": len(request_timings),
            "checkpoint_count": len(checkpoint_timings),
            "max_request_elapsed_ms": max(
                (x["request_elapsed_ms"] for x in request_timings if x["request_elapsed_ms"] is not None),
                default=None,
            ),
            "max_wait_elapsed_ms": max(
                (x["wait_elapsed_ms"] for x in request_timings), default=None
            ),
            "max_cycle_elapsed_ms": max(
                (x["cycle_elapsed_ms"] for x in request_timings), default=None
            ),
            "max_post_response_processing_ms": max(
                (x["post_response_processing_ms"] for x in request_timings if x["post_response_processing_ms"] is not None),
                default=None,
            ),
            "max_checkpoint_save_elapsed_ms": max(
                (x["save_elapsed_ms"] for x in checkpoint_timings), default=None
            ),
            "max_checkpoint_total_elapsed_ms": max(
                (x["checkpoint_total_ms"] for x in checkpoint_timings), default=None
            ),
        }
        save_provider_result(path, data)
        session.close()
    log_line(f"Kiwoom collection finished: requests={data['request_count']} close={data['summary']['valid_close_count']}/{len(items)}")
    return data


def write_universe(items: list[dict[str, str]], digest: str, stats: dict[str, int]) -> None:
    payload = {
        "target_date": TARGET_DATE,
        "source": str(MASTER_PATH.relative_to(ROOT)),
        "symbols_in_order": [item["symbol"] for item in items],
        "sha256_compact_json_utf8": digest,
        "stats": stats,
    }
    (OUT_DIR / f"universe_20261221_{RUN_ID}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with (OUT_DIR / f"universe_20261221_{RUN_ID}.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["symbol", "name"])
        writer.writeheader()
        writer.writerows(items)


def write_comparison(kis: dict[str, Any], kiwoom: dict[str, Any], items: list[dict[str, str]], digest: str) -> dict[str, Any]:
    kis_by = {row["symbol"]: row for row in kis["rows"]}
    kiwoom_by = {row["symbol"]: row for row in kiwoom["rows"]}
    fields = [
        "symbol", "name", "target_date", "kis_status", "kiwoom_status",
        "kis_http_status", "kiwoom_http_status", "kis_api_code", "kiwoom_api_code",
        "kis_open", "kiwoom_open", "kis_high", "kiwoom_high", "kis_low", "kiwoom_low",
        "kis_close", "kiwoom_close", "close_difference_kiwoom_minus_kis",
        "close_exact_match", "kis_volume", "kiwoom_volume", "volume_exact_match",
        "kis_trade_value_krw", "kiwoom_trade_value_krw", "trade_value_difference_kiwoom_minus_kis",
    ]
    output = []
    both_close = 0
    exact_close = 0
    exact_volume_count = 0
    both_volume = 0
    for item in items:
        k = kis_by[item["symbol"]]
        w = kiwoom_by[item["symbol"]]
        both_valid = bool(k.get("valid_close") and w.get("valid_close"))
        close_match = (k.get("close") == w.get("close")) if both_valid else None
        close_delta = (w["close"] - k["close"]) if both_valid else None
        if both_valid:
            both_close += 1
            exact_close += int(close_match is True)
        volume_both = k.get("volume") is not None and w.get("volume") is not None
        volume_match = (k.get("volume") == w.get("volume")) if volume_both else None
        if volume_both:
            both_volume += 1
            exact_volume_count += int(volume_match is True)
        k_trade, w_trade = k.get("trade_value_krw"), w.get("trade_value_krw")
        output.append({
            "symbol": item["symbol"], "name": item["name"], "target_date": TARGET_DATE,
            "kis_status": k.get("status"), "kiwoom_status": w.get("status"),
            "kis_http_status": k.get("http_status"), "kiwoom_http_status": w.get("http_status"),
            "kis_api_code": k.get("api_code"), "kiwoom_api_code": w.get("api_code"),
            "kis_open": k.get("open"), "kiwoom_open": w.get("open"),
            "kis_high": k.get("high"), "kiwoom_high": w.get("high"),
            "kis_low": k.get("low"), "kiwoom_low": w.get("low"),
            "kis_close": k.get("close"), "kiwoom_close": w.get("close"),
            "close_difference_kiwoom_minus_kis": close_delta,
            "close_exact_match": close_match,
            "kis_volume": k.get("volume"), "kiwoom_volume": w.get("volume"),
            "volume_exact_match": volume_match,
            "kis_trade_value_krw": k_trade, "kiwoom_trade_value_krw": w_trade,
            "trade_value_difference_kiwoom_minus_kis": (w_trade - k_trade) if k_trade is not None and w_trade is not None else None,
        })
    comparison_path = OUT_DIR / f"comparison_20261221_{RUN_ID}.csv"
    with comparison_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output)
    return {
        "universe_sha256": digest,
        "target_symbol_count": len(items),
        "kis_valid_close_count": kis["summary"]["valid_close_count"],
        "kiwoom_valid_close_count": kiwoom["summary"]["valid_close_count"],
        "both_valid_close_count": both_close,
        "close_exact_match_count": exact_close,
        "close_exact_match_pct_of_comparable": round(exact_close / both_close * 100, 4) if both_close else None,
        "close_exact_match_pct_of_universe": round(exact_close / len(items) * 100, 4) if items else None,
        "both_valid_volume_count": both_volume,
        "volume_exact_match_count": exact_volume_count,
        "volume_exact_match_pct_of_comparable": round(exact_volume_count / both_volume * 100, 4) if both_volume else None,
        "kis_95pct_close_target_met": kis["summary"]["valid_close_count"] / len(items) >= 0.95 if items else False,
        "kiwoom_95pct_close_target_met": kiwoom["summary"]["valid_close_count"] / len(items) >= 0.95 if items else False,
        "close_comparison_reference": "Kiwoom ka11081 is explicitly regular-session; KIS daily chart has no explicit exchange selector in the request.",
        "kis_summary": kis["summary"],
        "kiwoom_summary": kiwoom["summary"],
    }


def write_report(summary: dict[str, Any], stats: dict[str, int]) -> None:
    (OUT_DIR / f"summary_20261221_{RUN_ID}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# KIS·Kiwoom 2026-12-21 KRX 정규장 종가 비교",
        "",
        f"- 대상: P1 활성 마스터에서 추출한 고유 6자리 숫자 종목 {summary['target_symbol_count']}개",
        f"- 마스터 행: {stats['master_rows']}; 비숫자/공백 고유 코드 제외: {stats['excluded_non_six_digit_or_blank_unique_codes']}개",
        f"- 목록 SHA256: `{summary['universe_sha256']}`",
        "- 같은 코드 순서와 기준일을 두 공급자에 적용했습니다.",
        "- 키움은 정규장 전용 `ka11081`, 원주가 설정으로 조회했습니다. KIS 일봉 API 요청에는 거래소 선택 파라미터가 명시되지 않아 키움 정규장 결과와 교차 비교합니다.",
        "",
        "## 확보 결과",
        "",
        "| 공급자 | 유효 종가 | 확보율 | 유효 OHLC | 거래량 | 거래대금 | 요청 수 | 재시도 | 소요(초) | 종목/초 | 95% 목표 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, key in (("KIS", "kis_summary"), ("Kiwoom", "kiwoom_summary")):
        s = summary[key]
        lines.append(
            f"| {name} | {s['valid_close_count']} | {s['close_capture_pct']}% | {s['valid_ohlc_count']} | "
            f"{s['volume_availability_count']} | {s['trade_value_availability_count']} | {s['request_count']} | "
            f"{s['retry_count']} | {s['elapsed_seconds_total']} | {s['valid_close_symbols_per_second']} | "
            f"{'달성' if s['valid_close_count'] / s['target_symbol_count'] >= 0.95 else '미달'} |"
        )
    lines += [
        "",
        "## 종가 일치",
        "",
        f"- 양쪽 종가가 유효한 종목: {summary['both_valid_close_count']}",
        f"- 종가 완전 일치: {summary['close_exact_match_count']}",
        f"- 비교 가능한 표본 중 일치율: {summary['close_exact_match_pct_of_comparable']}%",
        f"- 전체 유니버스 대비 일치 종목: {summary['close_exact_match_pct_of_universe']}%",
        "- 키움 정규장 종가를 비교 기준으로 삼았습니다. 이는 외부 KRX 독립 원장 검증과 동일하지 않습니다.",
        "",
        "## 해석 제한",
        "",
        "- `ZERO_VOLUME_BAR_HALT_UNVERIFIED`는 거래량 0인 일봉입니다. 일봉 응답만으로 거래정지와 무거래를 확정 구분하지 않았습니다.",
        "- `NO_BAR_FOR_TARGET_DATE`, HTTP/API 오류, malformed response, network error, 중단 뒤 미시도 건은 각각 결과 CSV/JSON에 구분했습니다.",
        "- 가격 비교는 원주가 설정으로 수행했습니다. 실제 응답 필드만 사용했고 누락 값은 대체하지 않았습니다.",
        "- 수집 시 API 오류로 조기 중단된 공급자는 2,413개 전체 성능으로 비교할 수 없습니다.",
        "",
        "## 파일",
        "",
        f"- `kis_close_20261221_{RUN_ID}.csv/.json`, `kiwoom_close_20261221_{RUN_ID}.csv/.json`",
        f"- `comparison_20261221_{RUN_ID}.csv`, `universe_20261221_{RUN_ID}.csv/.json`, `benchmark_{RUN_ID}.log`",
    ]
    (OUT_DIR / f"summary_20261221_{RUN_ID}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def preflight() -> tuple[list[dict[str, str]], str, dict[str, int], dict[str, Any]]:
    items, digest, stats = load_universe()
    dotenv = read_dotenv()
    kis_key = setting("KIS_APP_KEY", dotenv)
    kis_secret = setting("KIS_APP_SECRET", dotenv)
    kiwoom_key_paths = [KIWOOM_APP_KEY_PATH, KIWOOM_FALLBACK_APP_KEY_PATH]
    kiwoom_secret_paths = [KIWOOM_SECRET_PATH, KIWOOM_FALLBACK_SECRET_PATH]
    can_read_kiwoom = any(path.is_file() and path.stat().st_size > 0 for path in kiwoom_key_paths) and any(
        path.is_file() and path.stat().st_size > 0 for path in kiwoom_secret_paths
    )
    kis_base = setting("KIS_BASE_URL", dotenv, "https://openapi.koreainvestment.com:9443")
    kiwoom_base = setting("KIWOOM_API_HOST", dotenv, "https://api.kiwoom.com")
    result = {
        "target_date": TARGET_DATE,
        "target_count": len(items),
        "universe_sha256": digest,
        "master_stats": stats,
        "kis_credentials_present": bool(kis_key and kis_secret),
        "kis_base_host": urlparse(kis_base).hostname,
        "kiwoom_credentials_present": can_read_kiwoom,
        "kiwoom_base_host": urlparse(kiwoom_base).hostname,
        "kis_interval_seconds": KIS_MIN_INTERVAL,
        "kiwoom_interval_seconds": KIWOOM_MIN_INTERVAL,
        "expected_min_quote_wall_seconds_kis": round(len(items) * KIS_MIN_INTERVAL, 1),
        "expected_min_quote_wall_seconds_kiwoom": round(len(items) * KIWOOM_MIN_INTERVAL, 1),
        "no_credentials_or_token_values_in_report": True,
    }
    return items, digest, stats, result


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated KIS pacing test with timing diagnostics; creates a timestamped output folder and never overwrites prior runs")
    parser.add_argument("--preflight-only", action="store_true", help="validate universe/config without API calls")
    parser.add_argument("--limit", type=int, default=100, help="number of symbols to request (default: 100)")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be >= 1")
    OUT_DIR.mkdir(parents=True, exist_ok=False)
    items, full_digest, stats, check = preflight()
    items = items[:args.limit]
    canonical = json.dumps([item["symbol"] for item in items], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    check["full_universe_sha256"] = full_digest
    check["target_count"] = len(items)
    check["sample_limit"] = args.limit
    check["kis_interval_seconds"] = KIS_MIN_INTERVAL
    check["expected_min_quote_wall_seconds_kis"] = round(max(0, len(items) - 1) * KIS_MIN_INTERVAL, 2)
    write_universe(items, digest, stats)
    (OUT_DIR / f"preflight_20261221_{RUN_ID}.json").write_text(json.dumps(check, ensure_ascii=False, indent=2), encoding="utf-8")
    log_line(f"Preflight: symbols={len(items)} sha256={digest} KIS_credentials={check['kis_credentials_present']} Kiwoom_credentials={check['kiwoom_credentials_present']}")
    log_line(f"KIS speed test sample: symbols={len(items)} pacing={KIS_MIN_INTERVAL:.2f}s output={OUT_DIR}")
    if args.preflight_only:
        return 0 if len(items) > 0 and check["kis_credentials_present"] else 2
    if not check["kis_credentials_present"]:
        log_line("KIS credential settings missing; KIS request skipped")
    providers: dict[str, dict[str, Any]] = {}
    providers["KIS"] = fetch_kis(items, digest, read_dotenv())
    kis_timing = providers["KIS"].get("timing_diagnostics", {})
    (OUT_DIR / f"kis_timing_diagnostics_{RUN_ID}.json").write_text(
        json.dumps(kis_timing, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if "KIS" not in providers:
        providers["KIS"] = load_checkpoint(OUT_DIR / f"kis_close_20261221_{RUN_ID}.json", "KIS", digest, items)
        providers["KIS"].setdefault("summary", summarize_provider(providers["KIS"]))
    if "Kiwoom" not in providers:
        providers["Kiwoom"] = load_checkpoint(OUT_DIR / f"kiwoom_close_20261221_{RUN_ID}.json", "Kiwoom", digest, items)
        providers["Kiwoom"].setdefault("summary", summarize_provider(providers["Kiwoom"]))
    comparison = write_comparison(providers["KIS"], providers["Kiwoom"], items, digest)
    summary = {
        "target_date": TARGET_DATE,
        "target_symbol_count": len(items),
        "universe_sha256": digest,
        "master_stats": stats,
        "benchmark_started_at": providers.get("KIS", {}).get("run_started_at"),
        "benchmark_finished_at": now_iso(),
        "kis_summary": providers["KIS"]["summary"],
        "kiwoom_summary": providers["Kiwoom"]["summary"],
        **comparison,
    }
    write_report(summary, stats)
    log_line("Benchmark final comparison written")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
