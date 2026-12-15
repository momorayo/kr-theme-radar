from __future__ import annotations
import json, threading, sys, time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
ROOT=Path(__file__).resolve().parents[2]; WEB=Path(__file__).resolve().parents[1]/"web"
STATE={"running":False,"message":"분석 범위를 선택하세요.","error":None,"result":None,"scope":None}; LOCK=threading.Lock(); CACHE=None

def run_analysis(scope):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from analyzer import analyze
    return analyze(scope)

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw): super().__init__(*a,directory=str(WEB),**kw)
    def log_message(self,fmt,*args): print("[project2]",fmt%args)
    def send_json(self,obj,status=200):
        b=json.dumps(obj,ensure_ascii=False).encode("utf-8"); self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(b))); self.send_header("Cache-Control","no-store"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        route=urlparse(self.path).path
        if route=="/api/results":
            with LOCK: result=CACHE
            if result is None: self.send_json({"available":False,"message":"T10·T30·T50·ALL 중 분석 범위를 선택해 실행하세요."})
            else: self.send_json(result)
        elif route=="/api/status":
            with LOCK: self.send_json(dict(STATE))
        elif route=="/": self.path="/performance.html"; super().do_GET()
        else: super().do_GET()
    def do_POST(self):
        global CACHE
        if urlparse(self.path).path!="/api/recalculate": self.send_json({"error":"Not found"},404); return
        try:
            length=int(self.headers.get("Content-Length","0")); payload=json.loads(self.rfile.read(length) or b"{}")
            scope=str(payload.get("scope",""))
            if scope not in {"T10","T30","T50","ALL"}: raise ValueError("분석 범위는 T10/T30/T50/ALL 중 하나를 선택해야 합니다.")
        except Exception as exc: self.send_json({"error":str(exc)},400); return
        with LOCK:
            if STATE["running"]: self.send_json({"error":"이미 시세 수집·분석 중입니다."},409); return
            CACHE=None; STATE.update({"running":True,"message":f"{scope} 토스 섹터 랭킹·선택 테마 구성종목 조회 시작","error":None,"result":None,"scope":scope})
        def worker():
            global CACHE
            worker_started=time.perf_counter(); print(f"[P2-TIMING] WORKER_START scope={scope}",flush=True)
            try:
                result=run_analysis(scope); CACHE=result
                print(f"[P2-TIMING] WORKER_TOTAL={time.perf_counter()-worker_started:.3f}s scope={scope}",flush=True)
                with LOCK: STATE.update({"running":False,"message":f"{scope} 분석 완료 · 테마 {result['theme_count']}개 · 현재가 {result['quote_success_count']}종목 수신 · 실패 {result['quote_failure_count']}종목","result":{"theme_count":result["theme_count"],"scope":scope,"generated_at":result["generated_at"],"quote_success_count":result["quote_success_count"],"quote_failure_count":result["quote_failure_count"]}})
            except Exception as exc:
                print(f"[P2-TIMING] WORKER_FAILED after={time.perf_counter()-worker_started:.3f}s error={exc}",flush=True)
                with LOCK: STATE.update({"running":False,"message":f"{scope} 분석 실패","error":str(exc),"result":None})
        threading.Thread(target=worker,daemon=True).start(); self.send_json({"ok":True,"message":f"{scope} 분석을 시작했습니다."},202)
if __name__=="__main__":
    server=ThreadingHTTPServer(("127.0.0.1",8766),Handler); print("KR Theme Performance Analyzer: http://127.0.0.1:8766"); print("종료하려면 Ctrl+C")
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
