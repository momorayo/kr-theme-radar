#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""네이버 테마 구성종목 cursor 페이지네이션 진단.

실행: python scripts/check_naver_theme_pagination.py
P1 운영 코드/DB는 수정하지 않습니다.
"""

from __future__ import annotations

import time
from urllib.parse import urlencode

import requests

BASE_URL = "https://stock.naver.com/api/domestic/market/theme/{theme_no}/stocklist"
THEMES = [("111", "지주사"), ("27", "자동차부품"), ("64", "2차전지")]
PAGE_SIZE = 100
TIMEOUT = (5, 20)


def fetch_page(session: requests.Session, theme_no: str, cursor: str | None = None):
    params = {
        "sortType": "marketCap",
        "sortDirection": "desc",
        "size": PAGE_SIZE,
    }
    if cursor:
        params["cursor"] = cursor
    url = BASE_URL.format(theme_no=theme_no) + "?" + urlencode(params)
    started = time.perf_counter()
    response = session.get(url, timeout=TIMEOUT)
    elapsed = time.perf_counter() - started
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise RuntimeError(f"Unexpected response for theme {theme_no}: {payload!r}")
    return payload, elapsed, url


def main() -> int:
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
        "Accept-Language": "ko-KR,ko;q=0.9",
        "Referer": "https://stock.naver.com/",
    })

    print("=== 네이버 테마 구성종목 cursor 페이지네이션 진단 ===")
    print("P1 운영 코드/DB 변경 없음")
    print("")

    for theme_no, theme_name in THEMES:
        print(f"--- {theme_name} (theme no={theme_no}) ---")
        try:
            first, first_sec, first_url = fetch_page(session, theme_no)
            first_items = first["items"]
            cursor = first.get("cursor")
            print(
                f"1페이지: items={len(first_items)}, hasNext={first.get('hasNext')!r}, "
                f"cursor={'있음' if cursor else '없음'}, {first_sec:.3f}s"
            )
            if not cursor or not first.get("hasNext"):
                print("2페이지 요청 생략: hasNext 또는 cursor가 없습니다.")
                print("")
                continue

            second, second_sec, second_url = fetch_page(session, theme_no, cursor)
            second_items = second["items"]
            first_codes = {
                str(item.get("itemCode")) for item in first_items if item.get("itemCode")
            }
            second_codes = {
                str(item.get("itemCode")) for item in second_items if item.get("itemCode")
            }
            overlap = first_codes & second_codes
            unique_total = len(first_codes | second_codes)
            print(
                f"2페이지: items={len(second_items)}, hasNext={second.get('hasNext')!r}, "
                f"cursor={'있음' if second.get('cursor') else '없음'}, {second_sec:.3f}s"
            )
            print(
                f"고유 종목코드: 1페이지={len(first_codes)}, "
                f"2페이지={len(second_codes)}, 중복={len(overlap)}, "
                f"두 페이지 합집합={unique_total}"
            )
            if second_items:
                print(
                    "2페이지 첫 종목:",
                    second_items[0].get("itemCode"),
                    second_items[0].get("itemName"),
                )
            print("2페이지 URL:", second_url)
        except requests.RequestException as exc:
            print(f"HTTP/네트워크 오류: {exc}")
        except Exception as exc:
            print(f"진단 오류: {type(exc).__name__}: {exc}")
        print("")
        time.sleep(0.2)

    print("판정: 두 페이지 합집합이 100개를 초과하고 중복이 없거나 적으면 100개 초과 조회가 확인됩니다.")
    print("참고: 이번 스크립트는 테마별 1·2페이지만 확인하며 전체 테마 수집이나 P1 변경은 수행하지 않습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
