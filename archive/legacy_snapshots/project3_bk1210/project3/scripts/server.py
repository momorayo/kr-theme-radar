from __future__ import annotations
import csv, json, os, sys, threading, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import (upsert_theme_data, get_themes, get_theme_detail, connect, now, save_articles,
                     latest_runs, save_intelligence_analysis, save_theme_daily_analysis,
                     get_theme_daily_analysis)
from providers import naver_news, load_dart_corp_map, dart_disclosures, dart_disclosure_document
from analyzer import classify_article, infer_theme_status, build_search_jobs
from theme_dictionary import ThemeDictionary
from theme_catalyst import analyze_theme_movement, compare_company_news, is_today_kst, kst_today
from p3_intelligence.integration import build_event_candidate, related_documents

BASE = Path(__file__).resolve().parents[2]
WEB = BASE / "project3" / "web"
PORT = int(os.getenv("P3_PORT", "8767"))
COLLECT_LOCK = threading.Lock()
DICTIONARY_PATH = BASE / "data" / "project3" / "theme_keyword_dictionary.json"
try:
    THEME_DICTIONARY = ThemeDictionary(DICTIONARY_PATH) if DICTIONARY_PATH.exists() else None
    DICTIONARY_ERROR = None
except Exception as exc:
    THEME_DICTIONARY = None
    DICTIONARY_ERROR = f"{type(exc).__name__}: {exc}"


def load_env():
    env = BASE / ".env"
    if not env.exists():
        return
    for raw in env.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def find_members_csv():
    processed = BASE / "data" / "processed"
    active = processed / "theme_members_active.csv"
    if active.exists():
        return active
    candidates = sorted(processed.glob("theme_group_members_*.csv"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def sync_project1_data():
    path = find_members_csv()
    if not path:
        return {"ok": False, "message": "P1 데이터 CSV를 찾지 못했습니다. P1에서 먼저 수집하세요."}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {"ok": False, "message": "P1 CSV가 비어 있습니다. P1 수집 결과를 확인하세요."}
    count = upsert_theme_data(rows)
    return {"ok": True, "file": str(path), "rows": len(rows), "themes": count,
            "message": f"P1 데이터 동기화 완료 · {len(rows)}행 · {count}개 테마"}


def _record_run(run_id, status, message, fetched_count):
    con = connect()
    try:
        con.execute("UPDATE collection_runs SET finished_at=?,status=?,message=?,fetched_count=? WHERE run_id=?",
                    (now(), status, message[:4000], fetched_count, run_id))
        con.commit()
    finally:
        con.close()


def collect_theme(code):
    if not COLLECT_LOCK.acquire(blocking=False):
        return {"ok": False, "message": "다른 뉴스·공시 수집 작업이 진행 중입니다."}
    run_id = None
    try:
        con = connect()
        cur = con.execute("INSERT INTO collection_runs(theme_code,started_at,status) VALUES(?,?,?)",
                          (code, now(), "RUNNING"))
        run_id = cur.lastrowid
        con.commit()
        con.close()
        theme, members, _ = get_theme_detail(code)
        if not theme:
            raise ValueError("테마를 찾을 수 없습니다. P1 데이터 동기화를 먼저 실행하세요.")
        if not members:
            raise ValueError("테마 구성 종목이 없습니다. P1 데이터의 종목코드를 확인하세요.")

        today = kst_today()
        analysis_date = today.isoformat()
        movement = analyze_theme_movement(members)
        movement["analysis_date"] = analysis_date
        if movement["classification"] in {"NO_BROAD_RISE", "판정 불가"}:
            result_payload = {"movement": movement, "news_analysis": {
                "verdict": "NOT_ANALYZED_NO_THEME_RISE", "label": "당일 테마 상승 확인 안 됨",
                "explanation": "P1 구성 종목 등락률에서 테마 상승 조건이 확인되지 않아 뉴스 검색을 생략했습니다.",
                "shared_drivers": [], "companies": {},
                "method": "RULE_BASED_SIGNAL_GROUPS_V1"}}
            save_theme_daily_analysis(code, analysis_date, result_payload)
            _record_run(run_id, "SKIPPED", "당일 테마 상승 조건 미충족 · 뉴스 검색 생략", 0)
            return {"ok": True, "status": "SKIPPED", "theme": theme, "fetched": 0,
                    "new_saved": 0, "articles": [], "movement": movement,
                    "news_analysis": result_payload["news_analysis"], "provider_success": {},
                    "errors": [], "message": "당일 테마 상승 조건이 확인되지 않아 뉴스 검색을 생략했습니다."}

        selected = movement.get("selected_members", [])
        articles: list[dict] = []
        errors: list[str] = []
        provider_success = {"NAVER_COMPANY": 0, "OPENDART": 0}
        news_by_company: dict[str, list[dict]] = {}
        # Only the selected 1 or top 3 constituents are searched. The Naver API
        # response is then restricted to the current KST calendar date.
        for selected_member in selected:
            company = str(selected_member.get("stock_name") or "").strip()
            if not company:
                continue
            news_by_company.setdefault(company, [])
            try:
                result = naver_news(company, display=100)
                provider_success["NAVER_COMPANY"] += 1
                todays = [item for item in result if is_today_kst(item.get("published_at"), today)]
                for item in todays:
                    item["_search_scope"] = "COMPANY"
                    item["_search_query"] = company
                    item["_search_subject"] = company
                    item["_selected_company"] = company
                news_by_company[company].extend(todays)
                articles.extend(todays)
            except Exception as exc:
                errors.append(f"네이버({company}): {type(exc).__name__}: {exc}")

        # OpenDART is also restricted to the selected companies and the same day.
        try:
            corp_map = load_dart_corp_map()
            for selected_member in selected:
                company = str(selected_member.get("stock_name") or "").strip()
                try:
                    result = dart_disclosures(selected_member["stock_code"], corp_map, days=0)
                    provider_success["OPENDART"] += 1
                    todays = [item for item in result if is_today_kst(item.get("published_at"), today)]
                    for item in todays:
                        item["_search_scope"] = "DART"
                        item["_search_query"] = company
                        item["_search_subject"] = company
                        item["_selected_company"] = company
                    news_by_company.setdefault(company, []).extend(todays)
                    articles.extend(todays)
                except Exception as exc:
                    errors.append(f"DART({company}): {type(exc).__name__}: {exc}")
        except Exception as exc:
            errors.append(f"DART 기업코드 목록: {type(exc).__name__}: {exc}")

        unique: dict[tuple, dict] = {}
        for article in articles:
            identity = article.get("url") or "|".join(str(article.get(k) or "") for k in
                                                        ("provider", "title", "description", "published_at"))
            key = (article.get("provider"), identity)
            if key not in unique:
                unique[key] = article
                unique[key]["_search_scopes"] = []
                unique[key]["_search_queries"] = []
                unique[key]["_selected_companies"] = []
            current = unique[key]
            for field, target in (("_search_scope", "_search_scopes"),
                                  ("_search_query", "_search_queries"),
                                  ("_selected_company", "_selected_companies")):
                value = article.get(field)
                if value and value not in current[target]:
                    current[target].append(value)

        dict_meta = THEME_DICTIONARY.metadata(code) if THEME_DICTIONARY else {
            "dictionary_version": "unavailable", "review_status": "UNAVAILABLE",
            "evidence_status": "UNAVAILABLE", "theme_search_terms": []}
        terms = dict_meta["theme_search_terms"]
        stock_names = [m["stock_name"] for m in members if m.get("stock_name")]
        for article in unique.values():
            article["analysis"] = classify_article(
                article, theme["theme_name"], stock_names, terms,
                article.get("_search_scopes", [])
            )
            article["analysis"].update({
                "dictionary": {"version": dict_meta["dictionary_version"],
                               "review_status": dict_meta["review_status"],
                               "evidence_status": dict_meta["evidence_status"],
                               "candidate_terms": terms},
                "search_queries": article.get("_search_queries", []),
                "search_lane": "선정 기업 당일 뉴스·공시",
                "selected_companies": article.get("_selected_companies", []),
                "analysis_date": analysis_date,
            })
            for key in ("_search_scopes", "_search_queries", "_selected_companies",
                        "_search_scope", "_search_query", "_search_subject", "_selected_company"):
                article.pop(key, None)

        saved = save_articles(code, list(unique.values()))
        _, _, stored = get_theme_detail(code)
        current_urls = {a.get("url") for a in unique.values() if a.get("url")}
        current_stored = [a for a in stored if a.get("url") in current_urls and
                          is_today_kst(a.get("published_at"), today)]
        # Download original XML only for today's selected-company filings.
        dart_original_attempts = 0
        for item in current_stored:
            analysis = item.setdefault("analysis", {})
            if str(item.get("source_type") or "").lower() == "dart" and dart_original_attempts < 5:
                raw_meta = item.get("raw_json") or {}
                if isinstance(raw_meta, str):
                    try:
                        raw_meta = json.loads(raw_meta)
                    except (ValueError, TypeError):
                        raw_meta = {}
                receipt = str(raw_meta.get("rcept_no") or "") if isinstance(raw_meta, dict) else ""
                title_candidate = build_event_candidate(item, analysis)
                if receipt and title_candidate:
                    dart_original_attempts += 1
                    try:
                        original = dart_disclosure_document(receipt)
                        item["source_document_text"] = original["text"]
                        item["source_document_meta"] = {"status": "FETCHED", "receipt_no": receipt,
                                                         "files": original["document_files"],
                                                         "truncated": original["truncated"]}
                    except Exception as doc_exc:
                        item["source_document_meta"] = {"status": "FAILED", "receipt_no": receipt,
                                                         "error": f"{type(doc_exc).__name__}: {doc_exc}"}
            analysis["intelligence_event"] = build_event_candidate(item, analysis)
            analysis["related_documents"] = related_documents(item, current_stored, limit=3)
            item.pop("source_document_text", None)
        intelligence_saved = save_intelligence_analysis(code, current_stored)
        _, _, stored = get_theme_detail(code)
        current_stored = [a for a in stored if a.get("url") in current_urls and
                          is_today_kst(a.get("published_at"), today)]

        # Compare article themes across selected companies. Search results with no
        # same-day publication timestamp are excluded rather than backfilled.
        news_analysis = compare_company_news(news_by_company, theme["theme_name"])
        result_payload = {"movement": movement, "news_analysis": news_analysis,
                          "selected_company_count": len(selected),
                          "same_day_article_count": len(unique),
                          "search_policy": "KST_TODAY_ONLY_TOP1_OR_TOP3"}
        save_theme_daily_analysis(code, analysis_date, result_payload)

        successes = sum(provider_success.values())
        if errors and successes:
            status = "PARTIAL"
        elif errors and not successes:
            status = "FAILED"
        elif unique:
            status = "SUCCESS"
        else:
            status = "EMPTY"
        message = "당일 선정 기업 뉴스·공시 분석 완료" if not errors else "일부 수집 실패: " + " | ".join(errors)
        _record_run(run_id, status, message, len(unique))
        return {"ok": bool(successes or unique or not errors), "status": status, "theme": theme,
                "fetched": len(unique), "new_saved": saved, "articles": current_stored,
                "movement": movement, "news_analysis": news_analysis,
                "intelligence_saved": intelligence_saved,
                "provider_success": provider_success, "errors": errors,
                "message": message}
    except Exception as exc:
        if run_id is not None:
            _record_run(run_id, "FAILED", f"{type(exc).__name__}: {exc}", 0)
        return {"ok": False, "status": "FAILED", "message": str(exc)}
    finally:
        COLLECT_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    def _json(self, payload, status=200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/health":
            self._json({"ok": True, "service": "project3", "port": PORT,
                        "naver_configured": bool(os.getenv("NAVER_CLIENT_ID") and os.getenv("NAVER_CLIENT_SECRET")),
                        "dart_configured": bool(os.getenv("DART_API_KEY")),
                        "theme_dictionary_loaded": THEME_DICTIONARY is not None,
                        "theme_dictionary_count": len(THEME_DICTIONARY.by_code) if THEME_DICTIONARY else 0,
                        "theme_dictionary_version": THEME_DICTIONARY.payload.get("version") if THEME_DICTIONARY else None,
                        "theme_dictionary_status": "CANDIDATE_NOT_PRODUCTION_VALIDATED",
                        "intelligence_core_version": "0.4.4",
                        "intelligence_features": ["daily_theme_breadth", "positive_return_concentration_gini", "top1_exclusion_check", "decision_diagnostics_ui", "theme_list_compact_return", "member_return_sort", "top1_or_top3_company_news", "kst_today_only", "semantic_driver_ontology_v2", "shared_driver_evidence_score", "shared_driver_comparison", "structured_event_candidate", "evidence_quote_audit", "bm25_related_documents"],
                        "theme_dictionary_error": DICTIONARY_ERROR})
            return
        if parsed.path == "/api/themes":
            self._json({"themes": get_themes()}); return
        if parsed.path == "/api/theme":
            code = urllib.parse.parse_qs(parsed.query).get("code", [""])[0]
            theme, members, articles = get_theme_detail(code)
            today = kst_today()
            articles = [a for a in articles if is_today_kst(a.get("published_at"), today)]
            status, explanation = infer_theme_status([a.get("analysis", {}) for a in articles])
            analysis_date = today.isoformat()
            daily_analysis = get_theme_daily_analysis(code, analysis_date)
            movement = analyze_theme_movement(members)
            self._json({"theme": theme, "members": members, "articles": articles,
                        "cause_status": status, "cause_explanation": explanation,
                        "daily_analysis": daily_analysis, "movement_preview": movement}); return
        if parsed.path == "/api/runs":
            self._json({"runs": latest_runs()}); return
        if parsed.path == "/api/sync":
            self._json(sync_project1_data()); return
        if parsed.path == "/":
            target = WEB / "index.html"
            if not target.exists():
                self.send_error(500, "P3 web/index.html not found"); return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/collect":
            code = urllib.parse.parse_qs(parsed.query).get("code", [""])[0]
            if not code:
                self._json({"ok": False, "message": "theme code required"}, 400); return
            self._json(collect_theme(code)); return
        self.send_error(404)

    def log_message(self, fmt, *args):
        print("[P3]", fmt % args)


if __name__ == "__main__":
    load_env()
    result = sync_project1_data()
    print("P1 데이터 동기화:", result)
    print(f"P3 Theme Catalyst Analyzer: http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
