from __future__ import annotations
import csv, json, os, time
from datetime import datetime
from pathlib import Path
from typing import Any
import requests

ROOT=Path(__file__).resolve().parents[2]
APP_KEY_FILE=ROOT/"30279526_appkey.txt"
SECRET_KEY_FILE=ROOT/"30279526_secretkey.txt"
HOST=os.environ.get("KIWOOM_API_HOST","https://api.kiwoom.com").rstrip("/")
API_PATH="/api/dostk/stkinfo"
API_ID="ka10001"
REQUEST_INTERVAL=float(os.environ.get("P2_KIWOOM_REQUEST_INTERVAL","0.25"))
TIMEOUT=20

def _secret(path:Path)->str:
    if not path.exists(): raise FileNotFoundError(f"키움 인증 파일이 없습니다: {path.name} (프로젝트 루트에 기존 인증 파일을 배치하세요.)")
    value=path.read_text(encoding="utf-8-sig").strip()
    if not value: raise ValueError(f"인증 파일이 비어 있습니다: {path.name}")
    return value

def _token(session:requests.Session)->str:
    r=session.post(HOST+"/oauth2/token",headers={"Content-Type":"application/json;charset=UTF-8"},json={"grant_type":"client_credentials","appkey":_secret(APP_KEY_FILE),"secretkey":_secret(SECRET_KEY_FILE)},timeout=TIMEOUT)
    r.raise_for_status(); data=r.json(); token=data.get("token")
    if not token: raise RuntimeError(f"키움 토큰 발급 실패: {data.get('return_code')} / {data.get('return_msg')}")
    return token

def _quote(session:requests.Session,token:str,code:str)->dict[str,Any]:
    headers={"Content-Type":"application/json;charset=UTF-8","authorization":f"Bearer {token}","api-id":API_ID,"cont-yn":"N","next-key":""}
    r=session.post(HOST+API_PATH,headers=headers,json={"stk_cd":code},timeout=TIMEOUT)
    r.raise_for_status(); data=r.json()
    if str(data.get("return_code","0"))!="0": raise RuntimeError(f"{data.get('return_code')} / {data.get('return_msg')}")
    # ka10001 fields are top-level; preserve signed strings for correct parsing.
    if not data.get("stk_cd") and not data.get("stk_nm"): raise RuntimeError("종목 기본정보 응답에 종목 식별 정보가 없습니다.")
    return {k:data.get(k) for k in ("stk_cd","stk_nm","cur_prc","pred_pre","flu_rt","trde_qty","open_pric","high_pric","low_pric","base_pric")}

def collect_quotes(stocks:dict[str,str])->dict[str,Any]:
    started=time.perf_counter(); session=requests.Session(); t=time.perf_counter(); token=_token(session); token_seconds=time.perf_counter()-t; quotes={}; errors=[]
    codes=list(stocks); request_seconds=0.0; sleep_seconds=0.0; slowest=0.0
    for idx,code in enumerate(codes,1):
        try:
            request_started=time.perf_counter(); q=_quote(session,token,code); elapsed=time.perf_counter()-request_started; request_seconds+=elapsed; slowest=max(slowest,elapsed)
            if q.get("flu_rt") in (None,"") or q.get("cur_prc") in (None,""):
                raise RuntimeError("시세 필수값(cur_prc/flu_rt) 누락")
            q["status"]="ok"; quotes[code]=q
        except Exception as exc:
            errors.append({"stk_cd":code,"stk_nm":stocks.get(code,""),"error":str(exc)})
        if idx<len(codes) and REQUEST_INTERVAL>0:
            time.sleep(REQUEST_INTERVAL); sleep_seconds+=REQUEST_INTERVAL
    collected=datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"[P2-TIMING] quote_token={token_seconds:.3f}s",flush=True)
    print(f"[P2-TIMING] quote_ka10001_total={request_seconds:.3f}s stocks={len(codes)} avg={(request_seconds/len(codes)) if codes else 0:.3f}s max={slowest:.3f}s",flush=True)
    print(f"[P2-TIMING] quote_throttle_sleep={sleep_seconds:.3f}s interval={REQUEST_INTERVAL}s",flush=True)
    out=ROOT/"data"/"processed"/"project2_quotes"; out.mkdir(parents=True,exist_ok=True)
    run_id=datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path=out/f"stock_quotes_{run_id}.csv"
    fields=["stk_cd","stk_nm","cur_prc","pred_pre","flu_rt","trde_qty","open_pric","high_pric","low_pric","base_pric","status","collected_at"]
    with csv_path.open("w",newline="",encoding="utf-8-sig") as fp:
        w=csv.DictWriter(fp,fieldnames=fields); w.writeheader()
        for code,q in quotes.items(): w.writerow({**q,"collected_at":collected})
    meta={"run_id":run_id,"collected_at":collected,"api_id":API_ID,"api_path":API_PATH,"requested_count":len(codes),"success_count":len(quotes),"failure_count":len(errors),"errors":errors,"csv_file":str(csv_path.relative_to(ROOT))}
    (out/f"stock_quotes_{run_id}.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    if not quotes: raise RuntimeError("모든 종목 시세 조회에 실패했습니다: "+(errors[0]["error"] if errors else "응답 없음"))
    print(f"[P2-TIMING] quote_collection_total={time.perf_counter()-started:.3f}s success={len(quotes)} failed={len(errors)}",flush=True)
    return {"quotes":quotes,"collected_at":collected,"success_count":len(quotes),"failure_count":len(errors),"errors":errors,"csv_file":str(csv_path.relative_to(ROOT))}
