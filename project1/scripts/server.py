from __future__ import annotations
import csv, json, threading, traceback
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import sys

ROOT = Path(__file__).resolve().parents[2]
WEB = Path(__file__).resolve().parents[1] / "web"
OUT = ROOT / "data" / "processed"
TOSS_MASTER = ROOT / "data" / "processed" / "toss" / "toss_theme_members_active.csv"
STATUS = {"running":False,"message":"대기 중","done":0,"total":0,"error":None,"last_result":None}
LOCK = threading.Lock()

def read_csv_rows(path):
    with path.open("r", newline="", encoding="utf-8-sig") as fp:
        return list(csv.DictReader(fp))

def load_data():
    active = TOSS_MASTER
    if active.exists():
        path = active
        source = "toss_active"
    else:
        candidates = sorted(OUT.glob("theme_group_members_*.csv"), key=lambda p:p.stat().st_mtime, reverse=True)
        if not candidates:
            return {"available":False,"message":"토스 테마 마스터가 없습니다. 토스 API 수집을 실행하세요.","themes":[],"members":[],"meta":{}}
        path = candidates[0]
        source = "archive"
    rows = read_csv_rows(path)
    themes = {}
    seen_pairs = set()
    for row in rows:
        code = str(row.get("thema_grp_cd","")).strip()
        name = str(row.get("thema_nm","")).strip()
        if not code: continue
        item = themes.setdefault(code, {"code":code,"name":name,"members":[]})
        stk = str(row.get("stk_cd","")).strip()
        pair = (code, stk)
        if stk and pair not in seen_pairs:
            seen_pairs.add(pair)
            item["members"].append({
                "code":stk.strip().upper().zfill(6) if stk.strip().isdigit() else stk.strip().upper(),
                "name":str(row.get("stk_nm","")).strip(),
                "price":str(row.get("cur_prc","")).strip(),
                "change_pct":str(row.get("flu_rt","")).strip(),
                "change_amount":str(row.get("pred_pre","")).strip(),
                "volume":str(row.get("acc_trde_qty","")).strip(),
            })
    theme_list = sorted(themes.values(), key=lambda x: (x["name"],x["code"]))
    unique_stocks = {m["code"] for t in theme_list for m in t["members"]}
    meta_path = OUT / "project1_active_metadata.json"
    meta = {}
    if meta_path.exists():
        try: meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception: meta = {}
    if not meta:
        meta = {"collected_at":datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
                "run_id":path.stem,"theme_count":len(theme_list),"membership_rows":len(rows),
                "unique_stocks":len(unique_stocks),"source":"Toss Invest API 수집 CSV","data_type":source}
    meta.update({"source":"Toss Invest API","theme_count":len(theme_list),
                 "membership_rows":len(rows),"unique_stocks":len(unique_stocks),
                 "data_type":source})
    return {"available":True,"themes":theme_list,"meta":meta,"members":len(seen_pairs)}

def start_collection():
    with LOCK:
        if STATUS["running"]:
            return False
        STATUS.update({"running":True,"message":"수집 시작","done":0,"total":0,"error":None,"last_result":None})
    def progress(msg, done, total):
        with LOCK: STATUS.update({"message":msg,"done":done,"total":total})
    def worker():
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from collector import collect
            result = collect(progress)
            with LOCK: STATUS.update({"running":False,"message":"수집 및 데이터 갱신 완료","done":result.get("sector_count",0),"total":result.get("sector_count",0),"last_result":result})
        except Exception as exc:
            with LOCK: STATUS.update({"running":False,"message":"수집 실패 — 기존 데이터 유지","error":str(exc)})
    threading.Thread(target=worker, daemon=True).start()
    return True

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,directory=str(WEB),**kwargs)
    def log_message(self, fmt, *args):
        print("[viewer]", fmt % args)
    def send_json(self, payload, status=200):
        data=json.dumps(payload,ensure_ascii=False).encode("utf-8")
        self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(data))); self.send_header("Cache-Control","no-store"); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        route=urlparse(self.path).path
        if route=="/api/data":
            try: self.send_json(load_data())
            except Exception as e: self.send_json({"available":False,"message":str(e)},500)
        elif route=="/api/status":
            with LOCK: self.send_json(dict(STATUS))
        elif route=="/":
            self.path="/index.html"; super().do_GET()
        else: super().do_GET()
    def do_POST(self):
        if urlparse(self.path).path!="/api/refresh":
            self.send_json({"ok":False,"message":"Not found"},404); return
        started=start_collection()
        if not started:
            self.send_json({"ok":False,"message":"이미 수집 중입니다."},409)
        else:
            self.send_json({"ok":True,"message":"수집을 시작했습니다."},202)

if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    server=ThreadingHTTPServer(("127.0.0.1",8765),Handler)
    print("KR Theme Data Viewer: http://127.0.0.1:8765")
    print("종료하려면 Ctrl+C")
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
