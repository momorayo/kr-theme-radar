from __future__ import annotations
import os, re, json, io, zipfile
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
import requests
import xml.etree.ElementTree as ET

NAVER_URL = "https://openapi.naver.com/v1/search/news.json"
DART_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
DART_CORPCODE_URL = "https://opendart.fss.or.kr/api/corpCode.xml"

def clean_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()

def naver_news(query: str, display: int = 30) -> list[dict[str, Any]]:
    client_id = os.getenv("NAVER_CLIENT_ID", "").strip()
    client_secret = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("네이버 뉴스 API 키가 설정되지 않았습니다. .env 파일을 확인하세요.")
    response = requests.get(
        NAVER_URL,
        params={"query": query, "display": min(max(display, 1), 100), "sort": "date"},
        headers={"X-Naver-Client-Id": client_id, "X-Naver-Client-Secret": client_secret},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    out = []
    for item in payload.get("items", []):
        pub = item.get("pubDate")
        try:
            published = parsedate_to_datetime(pub).isoformat() if pub else None
        except Exception:
            published = None
        out.append({
            "source_type": "news",
            "provider": "NAVER",
            "title": clean_html(item.get("title", "")),
            "description": clean_html(item.get("description", "")),
            "url": item.get("originallink") or item.get("link") or "",
            "provider_url": item.get("link") or "",
            "published_at": published,
            "raw_json": json.dumps(item, ensure_ascii=False),
        })
    return out

def load_dart_corp_map(cache_path: str = "data/cache/dart_corp_codes.json") -> dict[str, str]:
    import pathlib
    path = pathlib.Path(cache_path)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    key = os.getenv("DART_API_KEY", "").strip()
    if not key:
        return {}
    response = requests.get(DART_CORPCODE_URL, params={"crtfc_key": key}, timeout=30)
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        xml_bytes = zf.read("CORPCODE.xml")
    root = ET.fromstring(xml_bytes)
    mapping = {}
    for node in root.findall("list"):
        stock_code = (node.findtext("stock_code") or "").strip()
        corp_code = (node.findtext("corp_code") or "").strip()
        if stock_code and corp_code:
            mapping[stock_code.zfill(6)] = corp_code
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    return mapping

def dart_disclosures(stock_code: str, corp_map: dict[str, str], days: int = 7) -> list[dict[str, Any]]:
    key = os.getenv("DART_API_KEY", "").strip()
    corp_code = corp_map.get(str(stock_code).zfill(6))
    if not key or not corp_code:
        return []
    end = datetime.now().date()
    start = end - timedelta(days=days)
    response = requests.get(DART_LIST_URL, params={
        "crtfc_key": key,
        "corp_code": corp_code,
        "bgn_de": start.strftime("%Y%m%d"),
        "end_de": end.strftime("%Y%m%d"),
        "page_no": 1,
        "page_count": 100,
        "sort": "date",
        "sort_mth": "desc",
    }, timeout=20)
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") not in ("000", "013"):
        raise RuntimeError(f"DART 응답 오류: {payload.get('status')} {payload.get('message')}")
    out = []
    for item in payload.get("list", []):
        out.append({
            "source_type": "dart",
            "provider": "OPENDART",
            "title": item.get("report_nm", ""),
            "description": f"{item.get('corp_name','')} 공시 · {item.get('rcept_no','')}",
            "url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + str(item.get("rcept_no", "")),
            "provider_url": "",
            "published_at": item.get("rcept_dt"),
            "raw_json": json.dumps(item, ensure_ascii=False),
        })
    return out
