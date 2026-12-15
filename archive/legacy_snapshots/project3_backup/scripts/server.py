from __future__ import annotations
import csv, json, os, sys, threading, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import upsert_theme_data, get_themes, get_theme_detail, connect, now, save_articles
from providers import naver_news, load_dart_corp_map, dart_disclosures
from analyzer import classify_article, infer_theme_status

BASE = Path(__file__).resolve().parents[2]
WEB = BASE / "project3" / "web"
PORT = 8767
COLLECT_LOCK = threading.Lock()

def load_env():
    env = BASE / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k,v = line.split("=",1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

def find_members_csv():
    processed = BASE / "data" / "processed"
    active = processed / "theme_members_active.csv"
    if active.exists():
        return active
    candidates = sorted(processed.glob("theme_group_members_*.csv"), key=lambda p:p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None

def sync_project1_data():
    path = find_members_csv()
    if not path:
        return {"ok": False, "message": "P1 데이터 CSV를 찾지 못했습니다. P1에서 먼저 수집하세요."}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    upsert_theme_data(rows)
    return {"ok": True, "file": str(path), "rows": len(rows)}

def collect_theme(code):
    if not COLLECT_LOCK.acquire(blocking=False):
        return {"ok": False, "message": "다른 뉴스 수집 작업이 진행 중입니다."}
    con = connect()
    started = now()
    cur = con.execute("INSERT INTO collection_runs(theme_code,started_at,status) VALUES(?,?,?)",
                      (code, started, "RUNNING"))
    run_id = cur.lastrowid
    con.commit()
    con.close()
    try:
        theme, members, _ = get_theme_detail(code)
        if not theme:
            raise ValueError("테마를 찾을 수 없습니다. P1 데이터 동기화를 먼저 실행하세요.")
        articles = []
        errors = []
        queries = [theme["theme_name"]]
        queries.extend(m["stock_name"] for m in members[:8] if m.get("stock_name"))
        seen_queries = set()
        for query in queries:
            if query in seen_queries:
                continue
            seen_queries.add(query)
            try:
                articles.extend(naver_news(query, display=30))
            except Exception as exc:
                errors.append(f"뉴스 검색({query}): {exc}")
        corp_map = load_dart_corp_map()
        for member in members[:8]:
            try:
                articles.extend(dart_disclosures(member["stock_code"], corp_map, days=7))
            except Exception as exc:
                errors.append(f"DART({member['stock_name']}): {exc}")
        # Deduplicate within this collection by provider+URL.
        unique = {}
        for a in articles:
            key = (a.get("provider"), a.get("url"))
            if a.get("url"):
                unique[key] = a
        stock_names = [m["stock_name"] for m in members]
        for a in unique.values():
            a["analysis"] = classify_article(a, theme["theme_name"], stock_names)
        saved = save_articles(code, list(unique.values()))
        status = "SUCCESS" if unique else "EMPTY"
        message = "; ".join(errors) if errors else "수집 완료"
        con = connect()
        con.execute("UPDATE collection_runs SET finished_at=?,status=?,message=?,fetched_count=? WHERE run_id=?",
                    (now(), status, message, len(unique), run_id))
        con.commit()
        con.close()
        theme, members, stored = get_theme_detail(code)
        return {"ok": True, "theme": theme, "fetched": len(unique), "new_saved": saved,
                "articles": stored, "errors": errors}
    except Exception as exc:
        con = connect()
        con.execute("UPDATE collection_runs SET finished_at=?,status='FAILED',message=? WHERE run_id=?",
                    (now(), str(exc), run_id))
        con.commit()
        con.close()
        return {"ok": False, "message": str(exc)}
    finally:
        COLLECT_LOCK.release()

class Handler(BaseHTTPRequestHandler):
    def _json(self, payload, status=200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/themes":
            self._json({"themes": get_themes()}); return
        if parsed.path == "/api/theme":
            code = urllib.parse.parse_qs(parsed.query).get("code",[""])[0]
            theme, members, articles = get_theme_detail(code)
            status, explanation = infer_theme_status([a.get("analysis",{}) for a in articles])
            self._json({"theme":theme,"members":members,"articles":articles,
                        "cause_status":status,"cause_explanation":explanation}); return
        if parsed.path == "/api/sync":
            self._json(sync_project1_data()); return
        if parsed.path == "/":
            target = WEB / "index.html"
            data = target.read_bytes()
            self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data); return
        self.send_error(404)
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/collect":
            code = urllib.parse.parse_qs(parsed.query).get("code",[""])[0]
            if not code: self._json({"ok":False,"message":"theme code required"},400); return
            self._json(collect_theme(code)); return
        self.send_error(404)
    def log_message(self, fmt, *args):
        print("[P3]", fmt % args)

if __name__ == "__main__":
    load_env()
    BASE.mkdir(exist_ok=True)
    result = sync_project1_data()
    print("P1 데이터 동기화:", result)
    print(f"P3 Theme Catalyst Analyzer: http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
