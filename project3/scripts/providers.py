from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests

# The legacy Naver Search API endpoint is retained as an explicit adapter.
# NAVER API HUB credentials/endpoint may differ; do not silently guess a new URL.
NAVER_API_HUB_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"
DART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
DART_CORPCODE_URL = "https://opendart.fss.or.kr/api/corpCode.xml"
USER_AGENT = "KR-Theme-Catalyst-Analyzer/0.2"


def clean_html(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", value).strip()


def _response_json(response: requests.Response, provider: str) -> dict[str, Any]:
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"{provider} 응답이 JSON 형식이 아닙니다.") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"{provider} 응답 구조가 예상과 다릅니다.")
    return payload


def naver_news(query: str, display: int = 30) -> list[dict[str, Any]]:
    """Search NAVER API HUB News Search API (not the retired/legacy Developers endpoint)."""
    client_id = os.getenv("NAVER_CLIENT_ID", "").strip()
    client_secret = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("네이버 API HUB 키가 설정되지 않았습니다. 프로젝트 루트 .env를 확인하세요.")
    endpoint = os.getenv("NAVER_NEWS_API_URL", NAVER_API_HUB_URL).strip()
    response = requests.get(
        endpoint,
        params={"query": query, "display": min(max(int(display), 1), 100),
                "start": 1, "sort": "date", "format": "json"},
        headers={"X-NCP-APIGW-API-KEY-ID": client_id,
                 "X-NCP-APIGW-API-KEY": client_secret,
                 "User-Agent": USER_AGENT},
        timeout=(5, 20),
    )
    payload = _response_json(response, "NAVER API HUB 뉴스 검색")
    if "errorCode" in payload or "errorMessage" in payload:
        raise RuntimeError(f"NAVER API HUB 오류: {payload.get('errorCode')} {payload.get('errorMessage')}")
    items = payload.get("items", [])
    if not isinstance(items, list):
        raise RuntimeError("NAVER API HUB 응답에 items 배열이 없습니다.")
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pub = item.get("pubDate")
        try:
            published = parsedate_to_datetime(pub).isoformat() if pub else None
        except (TypeError, ValueError, OverflowError):
            published = None
        out.append({
            "source_type": "news", "provider": "NAVER",
            "title": clean_html(str(item.get("title", ""))),
            "description": clean_html(str(item.get("description", ""))),
            "url": str(item.get("originallink") or item.get("link") or "").strip(),
            "provider_url": str(item.get("link") or "").strip(),
            "published_at": published,
            "raw_json": json.dumps(item, ensure_ascii=False),
        })
    return out


def load_dart_corp_map(cache_path: str | Path = "data/cache/dart_corp_codes.json") -> dict[str, str]:
    path = Path(cache_path)
    if path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached:
                return {(str(k).strip().upper().zfill(6) if str(k).strip().isdigit() and len(str(k).strip()) <= 6 else str(k).strip().upper()): str(v) for k, v in cached.items()}
        except (OSError, ValueError, TypeError):
            # Corrupt cache is rebuilt from the official source below.
            pass
    key = os.getenv("DART_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DART_API_KEY가 설정되지 않았습니다.")
    response = requests.get(DART_CORPCODE_URL, params={"crtfc_key": key},
                            timeout=(5, 30), headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    try:
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            xml_name = next((n for n in archive.namelist() if n.upper().endswith("CORPCODE.XML")), None)
            if not xml_name:
                raise RuntimeError("DART 기업코드 ZIP에 CORPCODE.xml이 없습니다.")
            root = ET.fromstring(archive.read(xml_name))
    except (zipfile.BadZipFile, ET.ParseError) as exc:
        raise RuntimeError("DART 기업코드 응답을 해석할 수 없습니다.") from exc
    mapping: dict[str, str] = {}
    for node in root.findall("list"):
        stock_code = (node.findtext("stock_code") or "").strip()
        corp_code = (node.findtext("corp_code") or "").strip()
        if stock_code and corp_code:
            mapping[(stock_code.zfill(6) if stock_code.isdigit() and len(stock_code) <= 6 else stock_code.upper())] = corp_code
    if not mapping:
        raise RuntimeError("DART 기업코드 목록에서 상장 종목 코드를 찾지 못했습니다.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)
    return mapping


def dart_disclosures(stock_code: str, corp_map: dict[str, str], days: int = 7) -> list[dict[str, Any]]:
    key = os.getenv("DART_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DART_API_KEY가 설정되지 않았습니다.")
    raw_code = str(stock_code).strip().upper()
    normalized_code = raw_code.zfill(6) if raw_code.isdigit() and len(raw_code) <= 6 else raw_code
    corp_code = corp_map.get(normalized_code)
    if not corp_code:
        return []
    kst = timezone(timedelta(hours=9))
    end = datetime.now(kst).date()
    start = end - timedelta(days=max(0, min(int(days), 90)))
    response = requests.get(DART_LIST_URL, params={
        "crtfc_key": key, "corp_code": corp_code,
        "bgn_de": start.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
        "page_no": 1, "page_count": 100, "sort": "date", "sort_mth": "desc",
    }, timeout=(5, 20), headers={"User-Agent": USER_AGENT})
    payload = _response_json(response, "OpenDART")
    status = str(payload.get("status", ""))
    if status == "013":  # No data is a valid empty result in OpenDART.
        return []
    if status != "000":
        raise RuntimeError(f"DART 응답 오류: {status} {payload.get('message', '')}")
    rows = payload.get("list", [])
    if not isinstance(rows, list):
        raise RuntimeError("DART 응답의 list 구조가 올바르지 않습니다.")
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        receipt = str(item.get("rcept_no", "")).strip()
        if not receipt:
            continue
        out.append({
            "source_type": "dart", "provider": "OPENDART",
            "title": str(item.get("report_nm", "")).strip(),
            "description": f"{item.get('corp_name', '')} 공시 · {receipt}",
            "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}",
            "provider_url": "", "published_at": str(item.get("rcept_dt", "")) or None,
            "raw_json": json.dumps(item, ensure_ascii=False),
        })
    return out


def dart_disclosure_document(receipt_no: str, max_chars: int = 120_000) -> dict[str, Any]:
    """Download and extract an OpenDART original filing (API 2019003).

    Returns bounded plain text and source metadata. Never stores the API key or ZIP.
    """
    key = os.getenv("DART_API_KEY", "").strip()
    receipt = str(receipt_no or "").strip()
    if not key:
        raise RuntimeError("DART_API_KEY가 설정되지 않았습니다.")
    if not re.fullmatch(r"\d{14}", receipt):
        raise ValueError("DART 접수번호는 숫자 14자리여야 합니다.")
    response = requests.get(
        "https://opendart.fss.or.kr/api/document.xml",
        params={"crtfc_key": key, "rcept_no": receipt},
        timeout=(5, 30), headers={"User-Agent": USER_AGENT},
    )
    response.raise_for_status()
    content = response.content
    # OpenDART returns an error XML instead of ZIP for API errors.
    if not zipfile.is_zipfile(io.BytesIO(content)):
        try:
            error_root = ET.fromstring(content)
            status = error_root.findtext("status") or "UNKNOWN"
            message = error_root.findtext("message") or "원문 다운로드 실패"
        except ET.ParseError:
            status, message = "INVALID_RESPONSE", "DART 원문 응답이 ZIP/XML 형식이 아닙니다."
        raise RuntimeError(f"OpenDART 원문 오류: {status} {message}")
    chunks: list[str] = []
    files: list[str] = []
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.lower().endswith((".xml", ".html", ".htm", ".txt")):
                continue
            raw = archive.read(info)
            decoded = None
            for encoding in ("utf-8", "euc-kr", "cp949"):
                try:
                    decoded = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if decoded is None:
                decoded = raw.decode("utf-8", errors="replace")
            text = clean_html(decoded)
            if text:
                chunks.append(text)
                files.append(info.filename)
            if sum(len(x) for x in chunks) >= max_chars:
                break
    full_text = "\n".join(chunks)[:max_chars]
    if not full_text.strip():
        raise RuntimeError("DART 원문 ZIP에서 텍스트를 추출하지 못했습니다.")
    return {"receipt_no": receipt, "document_files": files,
            "text": full_text, "truncated": sum(map(len, chunks)) > max_chars}
