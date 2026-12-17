from __future__ import annotations
import csv, json, os, sys, threading, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import upsert_theme_data, get_themes, get_theme_detail, connect, now, save_articles, latest_runs
from providers import naver_news, load_dart_corp_map, dart_disclosures
from analyzer import classify_article, infer_theme_status, build_search_jobs
from theme_dictionary import ThemeDictionary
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

        articles, errors = [], []
        provider_success = {"NAVER_THEME": 0, "NAVER_COMPANY": 0, "OPENDART": 0}
        # Candidate dictionary terms guide queries only; all company-theme fits remain unverified.
        dict_meta = THEME_DICTIONARY.metadata(code) if THEME_DICTIONARY else {
            "dictionary_version": "unavailable", "review_status": "UNAVAILABLE",
            "evidence_status": "UNAVAILABLE", "theme_search_terms": []}
        terms = dict_meta["theme_search_terms"]
        # Search every distinct theme term directly. For constituent searches,
        # combine each company name with up to two theme-specific terms to keep
        # request volume bounded while avoiding company-name-only queries.
        search_jobs = build_search_jobs(theme["theme_name"], members, terms)

        for query, scope, subject in search_jobs:
            query = str(query).strip()
            if not query:
                continue
            try:
                result = naver_news(query, display=30)
                provider_success["NAVER_THEME" if scope == "THEME" else "NAVER_COMPANY"] += 1
                for article in result:
                    article["_search_scope"] = scope
                    article["_search_query"] = query
                    article["_search_subject"] = subject
                articles.extend(result)
            except Exception as exc:
                errors.append(f"네이버 {('테마' if scope == 'THEME' else '기업')} 검색({query}): {type(exc).__name__}: {exc}")

        # Preserve the existing conservative DART scope (top 8 constituents) to avoid
        # unbounded disclosure requests; news search above covers every constituent.
        try:
            corp_map = load_dart_corp_map()
            for member in members[:8]:
                try:
                    result = dart_disclosures(member["stock_code"], corp_map, days=7)
                    provider_success["OPENDART"] += 1
                    for article in result:
                        article["_search_scope"] = "DART"
                        article["_search_query"] = member["stock_name"]
                        article["_search_subject"] = member["stock_name"]
                    articles.extend(result)
                except Exception as exc:
                    errors.append(f"DART({member['stock_name']}): {type(exc).__name__}: {exc}")
        except Exception as exc:
            errors.append(f"DART 기업코드 목록: {type(exc).__name__}: {exc}")

        unique = {}
        for article in articles:
            identity = article.get("url") or "|".join(str(article.get(k) or "") for k in
                                                        ("provider", "title", "description", "published_at"))
            key = (article.get("provider"), identity)
            if key not in unique:
                unique[key] = article
                unique[key]["_search_scopes"] = []
                unique[key]["_search_queries"] = []
            current = unique[key]
            scope = article.get("_search_scope", "UNKNOWN")
            query = article.get("_search_query", "")
            if scope not in current["_search_scopes"]:
                current["_search_scopes"].append(scope)
            if query and query not in current["_search_queries"]:
                current["_search_queries"].append(query)
        stock_names = [m["stock_name"] for m in members if m.get("stock_name")]
        for article in unique.values():
            article["analysis"] = classify_article(
                article, theme["theme_name"], stock_names, terms,
                article.get("_search_scopes", [])
            )
            article["analysis"]["dictionary"] = {
                "version": dict_meta["dictionary_version"],
                "review_status": dict_meta["review_status"],
                "evidence_status": dict_meta["evidence_status"],
                "candidate_terms": terms,
            }
            article.pop("_search_scopes", None)
            article["analysis"]["search_queries"] = article.pop("_search_queries", [])
            article["analysis"]["search_lane"] = (
                "테마 직접 검색" if "THEME" in article["analysis"]["search_scopes"] else
                "기업 개별 검색" if "COMPANY" in article["analysis"]["search_scopes"] else "공시 검색"
            )
        saved = save_articles(code, list(unique.values()))

        successes = sum(provider_success.values())
        if errors and successes:
            status = "PARTIAL"
        elif errors and not successes:
            status = "FAILED"
        elif unique:
            status = "SUCCESS"
        else:
            status = "EMPTY"
        message = "수집 완료" if not errors else "일부 수집 실패: " + " | ".join(errors)
        _record_run(run_id, status, message, len(unique))
        _, _, stored = get_theme_detail(code)
        for item in stored:
            item.setdefault("analysis", {})["intelligence_event"] = build_event_candidate(item, item.get("analysis", {}))
            item["analysis"]["related_documents"] = related_documents(item, stored, limit=3)
        return {"ok": bool(successes or unique), "status": status, "theme": theme,
                "fetched": len(unique), "new_saved": saved, "articles": stored,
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
                        "intelligence_core_version": "0.2.0",
                        "intelligence_features": ["structured_event_candidate", "evidence_quote_audit", "bm25_related_documents"],
                        "theme_dictionary_error": DICTIONARY_ERROR})
            return
        if parsed.path == "/api/themes":
            self._json({"themes": get_themes()}); return
        if parsed.path == "/api/theme":
            code = urllib.parse.parse_qs(parsed.query).get("code", [""])[0]
            theme, members, articles = get_theme_detail(code)
            for item in articles:
                item.setdefault("analysis", {})["intelligence_event"] = build_event_candidate(item, item.get("analysis", {}))
                item["analysis"]["related_documents"] = related_documents(item, articles, limit=3)
            status, explanation = infer_theme_status([a.get("analysis", {}) for a in articles])
            self._json({"theme": theme, "members": members, "articles": articles,
                        "cause_status": status, "cause_explanation": explanation}); return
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
