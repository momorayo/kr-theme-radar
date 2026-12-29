from __future__ import annotations

import csv
import json
import re
import sys
import time
from datetime import datetime
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse, parse_qs

import requests

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "processed" / "theme_comparison"
NAVER_BASE = "https://finance.naver.com"
NAVER_THEME_LIST = f"{NAVER_BASE}/sise/theme.naver"
TIMEOUT = (5, 20)
REQUEST_DELAY = 0.25
MAX_THEME_PAGES = 30
MAX_MEMBER_PAGES = 20
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class AnchorParser(HTMLParser):
    """Collect anchors and their visible text without requiring BeautifulSoup."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[dict[str, str]] = []
        self._href: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self._finish()
            self._href = dict(attrs).get("href") or ""
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a":
            self._finish()

    def close(self) -> None:
        super().close()
        self._finish()

    def _finish(self) -> None:
        if self._href is not None:
            label = re.sub(r"\s+", " ", "".join(self._parts)).strip()
            self.anchors.append({"href": self._href, "text": label})
        self._href = None
        self._parts = []


def get_html(session: requests.Session, url: str) -> str:
    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "euc-kr"
    return response.text


def parse_anchors(html: str) -> list[dict[str, str]]:
    parser = AnchorParser()
    parser.feed(html)
    parser.close()
    return parser.anchors


def naver_theme_id(href: str) -> str | None:
    parsed = urlparse(urljoin(NAVER_BASE, href))
    if "sise_group_detail.naver" not in parsed.path:
        return None
    values = parse_qs(parsed.query).get("no", [])
    return values[0] if values and values[0].isdigit() else None


def naver_stock_code(href: str) -> str | None:
    parsed = urlparse(urljoin(NAVER_BASE, href))
    if not parsed.path.endswith("/item/main.naver"):
        return None
    values = parse_qs(parsed.query).get("code", [])
    if values and re.fullmatch(r"\d{6}", values[0]):
        return values[0]
    return None


def _naver_api_json(
    session: requests.Session, path: str
) -> Any:
    url = f"https://m.stock.naver.com{path}"
    response = session.get(
        url,
        headers={
            "Accept": "application/json",
            "Accept-Language": "ko-KR,ko;q=0.9",
            "Referer": "https://m.stock.naver.com/",
        },
        timeout=TIMEOUT,
    )
    if not response.ok:
        preview = response.text[:300].replace("\n", " ")
        raise RuntimeError(
            f"Naver API HTTP {response.status_code}; "
            f"url={response.url}; content_type={response.headers.get('Content-Type', '')}; "
            f"body={preview}"
        )
    try:
        return response.json()
    except ValueError as exc:
        preview = response.text[:300].replace("\n", " ")
        raise RuntimeError(
            f"Naver API returned non-JSON; url={response.url}; "
            f"content_type={response.headers.get('Content-Type', '')}; body={preview}"
        ) from exc


def collect_naver(
    session: requests.Session,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # finance.naver.com PC theme pages now redirect to the stock.naver.com SPA.
    # Use the currently observed mobile JSON endpoints instead:
    # /api/stocks/theme?page=N&pageSize=100
    # /api/stocks/theme/{no}?pageSize=100
    themes_by_id: dict[str, dict[str, Any]] = {}
    list_pages: list[dict[str, Any]] = []
    total_count: int | None = None
    listed_count = 0

    for page in range(1, MAX_THEME_PAGES + 1):
        payload = _naver_api_json(
            session, f"/api/stocks/theme?page={page}&pageSize=100"
        )
        groups = payload.get("groups", []) if isinstance(payload, dict) else []
        if not isinstance(groups, list):
            raise RuntimeError(
                f"Naver theme list 'groups' is not an array: {type(groups).__name__}"
            )
        found = 0
        listed_count += len(groups)
        for group in groups:
            if not isinstance(group, dict):
                continue
            theme_id = str(group.get("no") or "").strip()
            name = str(group.get("name") or "").strip()
            if theme_id and name:
                themes_by_id.setdefault(
                    theme_id, {"id": theme_id, "name": name, "members": []}
                )
                found += 1
        if isinstance(payload, dict) and payload.get("totalCount") is not None:
            try:
                total_count = int(payload["totalCount"])
            except (TypeError, ValueError):
                pass
        list_pages.append({
            "page": page,
            "theme_count": found,
            "listed_count": listed_count,
            "unique_theme_count": len(themes_by_id),
            "total_count": total_count,
            "source": "m.stock.naver.com/api/stocks/theme",
        })
        print(
            f"[NAVER] 테마 목록 {page}페이지: {found}개 / "
            f"API 누적 {listed_count}개 / 고유 테마 {len(themes_by_id)}개"
            + (f" / totalCount {total_count}개" if total_count is not None else "")
        )
        # totalCount is the number of list entries, while themes_by_id is
        # deduplicated by theme ID. Compare it with listed_count, not the
        # unique count. A short page is also a reliable end-of-list signal.
        if found == 0 or (
            total_count is not None and listed_count >= total_count
        ) or len(groups) < 100:
            break
        time.sleep(REQUEST_DELAY)

    if not themes_by_id:
        raise RuntimeError(
            "네이버 테마 목록 API 응답에서 groups를 찾지 못했습니다. "
            "HTTP 상태·응답 본문·Content-Type을 확인하세요."
        )

    themes = list(themes_by_id.values())
    for index, theme in enumerate(themes, 1):
        members: dict[str, str] = {}
        cursor: str | None = None
        seen_cursors: set[str] = set()
        page_count = 0

        while True:
            params = {
                "sortType": "marketCap",
                "sortDirection": "desc",
                "size": 100,
            }
            if cursor:
                params["cursor"] = cursor
            url = (
                f"https://stock.naver.com/api/domestic/market/theme/"
                f"{theme['id']}/stocklist"
            )
            response = session.get(
                url,
                params=params,
                headers={
                    "Accept": "application/json",
                    "Accept-Language": "ko-KR,ko;q=0.9",
                    "Referer": "https://stock.naver.com/",
                },
                timeout=TIMEOUT,
            )
            if not response.ok:
                preview = response.text[:300].replace("\\n", " ")
                raise RuntimeError(
                    f"Naver theme stocklist HTTP {response.status_code}; "
                    f"theme={theme['name']} ({theme['id']}); url={response.url}; "
                    f"content_type={response.headers.get('Content-Type', '')}; "
                    f"body={preview}"
                )
            try:
                payload = response.json()
            except ValueError as exc:
                preview = response.text[:300].replace("\\n", " ")
                raise RuntimeError(
                    f"Naver theme stocklist returned non-JSON; "
                    f"theme={theme['name']} ({theme['id']}); url={response.url}; "
                    f"content_type={response.headers.get('Content-Type', '')}; "
                    f"body={preview}"
                ) from exc

            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise RuntimeError(
                    f"Naver theme stocklist has unexpected response shape: "
                    f"theme={theme['name']} ({theme['id']}); payload={payload!r}"
                )

            page_count += 1
            stocks = payload["items"]
            for stock in stocks:
                if not isinstance(stock, dict):
                    continue
                code = str(stock.get("itemCode") or "").strip().upper()
                name = str(stock.get("itemName") or "").strip()
                if re.fullmatch(r"[0-9A-Z]{6}", code) and name:
                    members.setdefault(code, name)

            has_next = payload.get("hasNext") is True
            next_cursor = payload.get("cursor")
            if not has_next:
                break
            if not isinstance(next_cursor, str) or not next_cursor:
                raise RuntimeError(
                    f"Naver theme stocklist says hasNext=true without cursor: "
                    f"theme={theme['name']} ({theme['id']})"
                )
            if next_cursor in seen_cursors:
                raise RuntimeError(
                    f"Naver theme stocklist repeated cursor: "
                    f"theme={theme['name']} ({theme['id']}); cursor={next_cursor}"
                )
            if page_count >= MAX_MEMBER_PAGES:
                raise RuntimeError(
                    f"Naver theme stocklist exceeded {MAX_MEMBER_PAGES} pages: "
                    f"theme={theme['name']} ({theme['id']})"
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        theme["members"] = [
            {"code": code, "name": name} for code, name in sorted(members.items())
        ]
        theme["member_source"] = (
            "stock.naver.com/api/domestic/market/theme/{no}/stocklist (cursor pagination)"
        )
        theme["member_page_count"] = page_count
        if index % 20 == 0 or index == len(themes):
            print(
                f"[NAVER] 구성종목 {index}/{len(themes)} 테마 완료 "
                f"(현재 {theme['name']}: {len(members)}종목, {page_count}페이지)"
            )
        time.sleep(REQUEST_DELAY)

    return themes, list_pages


def _find_dict_list(payload: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    """Find the first non-empty list of dictionaries under the preferred response keys.

    Toss responses may wrap the actual array in one or more envelope objects.
    Check preferred keys at each level before descending into nested values.
    """
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                rows = [item for item in value if isinstance(item, dict)]
                if rows:
                    return rows
        for value in payload.values():
            found = _find_dict_list(value, keys)
            if found:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _find_dict_list(value, keys)
            if found:
                return found
    return []


def first_list(payload: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    return _find_dict_list(payload, keys)


def collect_toss() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    # Reuse the project's existing authenticated client and shared rate limiter.
    sys.path.insert(0, str(ROOT / "project1" / "scripts"))
    from toss_client import TossClient

    client = TossClient()
    payload = client.sectors()
    sectors = first_list(payload, ("sectors", "items", "data"))
    if not sectors:
        raise RuntimeError(
            "Toss /api/v1/sectors 응답에서 테마 배열을 찾지 못했습니다. "
            "원본 응답은 별도 저장 후 응답 구조를 점검해야 합니다."
        )

    themes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for sector in sectors:
        sector_id = str(
            sector.get("sectorId") or sector.get("sector_id") or sector.get("id") or ""
        ).strip()
        name = str(
            sector.get("sectorName") or sector.get("sector_name") or sector.get("name") or ""
        ).strip()
        if not sector_id or not name or sector_id in seen_ids:
            continue
        seen_ids.add(sector_id)
        themes.append({
            "id": sector_id,
            "name": name,
            "parent_sector_id": sector.get("parentSectorId", sector.get("parent_sector_id")),
            "members": [],
        })

    if not themes:
        raise RuntimeError("Toss 테마 정규화 결과가 0개입니다.")

    for index, theme in enumerate(themes, 1):
        detail = client.sector_stocks(theme["id"], market_country="KR")
        stocks = first_list(detail, ("stocks", "items", "data", "sectorStocks"))
        members: dict[str, str] = {}
        for stock in stocks:
            code = str(
                stock.get("symbol") or stock.get("stockCode") or stock.get("code") or ""
            ).strip().upper()
            if code.isdigit() and len(code) <= 6:
                code = code.zfill(6)
            if not re.fullmatch(r"[0-9A-Z]{6}", code):
                continue
            name = str(stock.get("stockName") or stock.get("name") or "").strip()
            if name:
                members.setdefault(code, name)
        theme["members"] = [
            {"code": code, "name": name}
            for code, name in sorted(members.items())
        ]
        if index % 20 == 0 or index == len(themes):
            print(f"[TOSS] 구성종목 {index}/{len(themes)} 테마 완료")

    return themes, {
        "api": "GET /api/v1/sectors and GET /api/v1/sectors/{sectorId}/stocks",
        "sector_count_from_response": len(sectors),
    }


def norm_name(value: str) -> str:
    value = re.sub(r"\([^)]*\)", "", value)
    return re.sub(r"[\s·ㆍ\-_&+]", "", value).lower()


def member_codes(theme: dict[str, Any]) -> set[str]:
    return {str(item["code"]) for item in theme.get("members", []) if item.get("code")}


def compare_themes(
    naver: list[dict[str, Any]], toss: list[dict[str, Any]]
) -> dict[str, Any]:
    naver_by_name = {norm_name(t["name"]): t for t in naver}
    toss_by_name = {norm_name(t["name"]): t for t in toss}
    common_keys = sorted(set(naver_by_name) & set(toss_by_name))

    exact_matches = []
    for key in common_keys:
        nt, tt = naver_by_name[key], toss_by_name[key]
        nc, tc = member_codes(nt), member_codes(tt)
        union = nc | tc
        exact_matches.append({
            "naver_theme": nt["name"],
            "naver_id": nt["id"],
            "toss_theme": tt["name"],
            "toss_id": tt["id"],
            "naver_member_count": len(nc),
            "toss_member_count": len(tc),
            "common_stock_count": len(nc & tc),
            "naver_only_stock_count": len(nc - tc),
            "toss_only_stock_count": len(tc - nc),
            "member_jaccard_pct": round(len(nc & tc) / len(union) * 100, 2) if union else None,
            "naver_only_codes": sorted(nc - tc),
            "toss_only_codes": sorted(tc - nc),
        })

    naver_only = [t for t in naver if norm_name(t["name"]) not in toss_by_name]
    toss_only = [t for t in toss if norm_name(t["name"]) not in naver_by_name]

    # Suggest differently named themes with overlapping constituent stocks.
    candidates = []
    for nt in naver_only:
        nc = member_codes(nt)
        if not nc:
            continue
        scored = []
        for tt in toss_only:
            tc = member_codes(tt)
            if not tc:
                continue
            union = nc | tc
            overlap = len(nc & tc)
            score = overlap / len(union) if union else 0.0
            if score >= 0.30 and overlap >= 2:
                scored.append((score, overlap, tt))
        for score, overlap, tt in sorted(scored, key=lambda x: (x[0], x[1]), reverse=True)[:3]:
            candidates.append({
                "naver_theme": nt["name"],
                "toss_theme": tt["name"],
                "common_stock_count": overlap,
                "member_jaccard_pct": round(score * 100, 2),
                "name_similarity_pct": round(
                    SequenceMatcher(None, norm_name(nt["name"]), norm_name(tt["name"])).ratio() * 100, 2
                ),
            })

    return {
        "naver_theme_count": len(naver),
        "toss_theme_count": len(toss),
        "same_name_theme_count": len(common_keys),
        "naver_only_theme_count": len(naver_only),
        "toss_only_theme_count": len(toss_only),
        "same_name_theme_rate_vs_naver_pct": round(len(common_keys) / len(naver) * 100, 2) if naver else 0,
        "same_name_theme_rate_vs_toss_pct": round(len(common_keys) / len(toss) * 100, 2) if toss else 0,
        "matched_theme_member_jaccard_avg_pct": round(
            sum(x["member_jaccard_pct"] or 0 for x in exact_matches) / len(exact_matches), 2
        ) if exact_matches else None,
        "unique_naver_stocks": len(set().union(*(member_codes(t) for t in naver))),
        "unique_toss_stocks": len(set().union(*(member_codes(t) for t in toss))),
        "naver_themes_without_members": sum(not member_codes(t) for t in naver),
        "toss_themes_without_members": sum(not member_codes(t) for t in toss),
        "same_name_matches": exact_matches,
        "naver_only_themes": [
            {"id": t["id"], "name": t["name"], "member_count": len(member_codes(t))}
            for t in naver_only
        ],
        "toss_only_themes": [
            {"id": t["id"], "name": t["name"], "member_count": len(member_codes(t))}
            for t in toss_only
        ],
        "different_name_overlap_candidates": candidates,
    }


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Referer": NAVER_THEME_LIST})

    print("=== 네이버 vs Toss 테마 데이터 비교 ===")
    print("[1/3] 네이버 테마/구성종목 수집")
    naver, naver_pages = collect_naver(session)

    print("[2/3] Toss 테마/구성종목 수집")
    toss, toss_meta = collect_toss()

    print("[3/3] 테마명·종목코드 기준 비교")
    result = compare_themes(naver, toss)
    result.update({
        "run_id": run_id,
        "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "naver_source": "Naver mobile JSON theme list plus stock.naver.com/api/domestic/market/theme/{no}/stocklist cursor pagination (unofficial public endpoints)",
        "naver_list_pages": naver_pages,
        "toss_source": toss_meta,
        "matching_rule": "정규화 테마명 완전 일치; 종목코드 기준 구성 비교; 별도 이름 유사 후보는 Jaccard 30% 이상 및 공통 2종목 이상",
    })

    (OUT_DIR / f"naver_themes_{run_id}.json").write_text(
        json.dumps(naver, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / f"toss_themes_{run_id}.json").write_text(
        json.dumps(toss, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / f"comparison_{run_id}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_csv(
        OUT_DIR / f"theme_name_matches_{run_id}.csv",
        result["same_name_matches"],
        ["naver_theme", "toss_theme", "naver_member_count", "toss_member_count",
         "common_stock_count", "naver_only_stock_count", "toss_only_stock_count",
         "member_jaccard_pct"],
    )
    write_csv(
        OUT_DIR / f"naver_only_themes_{run_id}.csv",
        result["naver_only_themes"],
        ["id", "name", "member_count"],
    )
    write_csv(
        OUT_DIR / f"toss_only_themes_{run_id}.csv",
        result["toss_only_themes"],
        ["id", "name", "member_count"],
    )
    write_csv(
        OUT_DIR / f"different_name_candidates_{run_id}.csv",
        result["different_name_overlap_candidates"],
        ["naver_theme", "toss_theme", "common_stock_count",
         "member_jaccard_pct", "name_similarity_pct"],
    )

    print("\n=== 비교 요약 ===")
    print(f"네이버 테마: {result['naver_theme_count']}")
    print(f"Toss 테마: {result['toss_theme_count']}")
    print(f"동일 이름 테마: {result['same_name_theme_count']}")
    print(f"네이버 전용: {result['naver_only_theme_count']}")
    print(f"Toss 전용: {result['toss_only_theme_count']}")
    print(f"공통 테마 평균 구성종목 Jaccard: {result['matched_theme_member_jaccard_avg_pct']}%")
    print(f"네이버 구성종목 미수집 테마: {result['naver_themes_without_members']}")
    print(f"Toss 구성종목 미수집 테마: {result['toss_themes_without_members']}")
    print(f"\n결과 폴더: {OUT_DIR}")
    print("주의: Naver 테마 페이지는 비공식 웹 수집이며 페이지 구조/접근 정책 변경에 영향을 받을 수 있습니다.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n사용자 중단", file=sys.stderr)
        raise SystemExit(130)
    except Exception as exc:
        print(f"\n비교 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
