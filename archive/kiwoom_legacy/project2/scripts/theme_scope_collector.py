from __future__ import annotations
import os, time
from datetime import datetime
from typing import Any
import requests

HOST=os.environ.get("KIWOOM_API_HOST","https://api.kiwoom.com").rstrip("/")
API_PATH="/api/dostk/thme"
GROUP_API_ID="ka90001"
DETAIL_API_ID="ka90002"
REQUEST_DELAY=float(os.environ.get("P2_THEME_REQUEST_INTERVAL","0.30"))
TIMEOUT=30
# Preserve the existing P2 ranking definition: 10-day period-return upper ranking.
# flu_pl_amt_tp=3 would mean intraday change-rate ranking and is a separate policy choice.
GROUP_BODY={"qry_tp":"0","stk_cd":"","date_tp":"10","thema_nm":"","flu_pl_amt_tp":"1","stex_tp":"1"}

def _secret(root,name):
    path=root/name
    if not path.exists(): raise FileNotFoundError(f"프로젝트 루트에 인증 파일이 없습니다: {name}")
    value=path.read_text(encoding="utf-8-sig").strip()
    if not value: raise ValueError(f"인증 파일이 비어 있습니다: {name}")
    return value

def _token(session,root):
    r=session.post(HOST+"/oauth2/token",headers={"Content-Type":"application/json;charset=UTF-8"},json={"grant_type":"client_credentials","appkey":_secret(root,"30279526_appkey.txt"),"secretkey":_secret(root,"30279526_secretkey.txt")},timeout=TIMEOUT)
    r.raise_for_status(); data=r.json(); token=data.get("token")
    if not token: raise RuntimeError(f"키움 토큰 발급 실패: {data.get('return_code')} / {data.get('return_msg')}")
    return token

def _post(session,token,api_id,body,cont_yn="N",next_key=""):
    headers={"Content-Type":"application/json;charset=UTF-8","authorization":f"Bearer {token}","api-id":api_id,"cont-yn":cont_yn,"next-key":next_key}
    last=None
    for attempt in range(3):
        try:
            r=session.post(HOST+API_PATH,headers=headers,json=body,timeout=TIMEOUT); data=r.json()
            if r.status_code!=200: raise RuntimeError(f"HTTP {r.status_code}: {data.get('return_msg','응답 오류')}")
            if str(data.get("return_code","0"))!="0": raise RuntimeError(f"Kiwoom {data.get('return_code')}: {data.get('return_msg','API 오류')}")
            return data,r.headers.get("cont-yn","N"),r.headers.get("next-key","")
        except Exception as exc:
            last=exc
            if attempt<2: time.sleep(1.5*(attempt+1))
    raise RuntimeError(f"{api_id} 호출 실패: {last}")

def _pages(session,token,api_id,body,key,max_items=None):
    """Fetch pages in API order; stop as soon as max_items have been collected.

    ka90001 does not expose a documented page-size/top-N request field. For
    T10/T30/T50 we therefore consume only as many response pages as needed,
    then keep the first N rows in the API's already-ranked order. ALL reads
    every page.
    """
    rows=[]; cont="N"; cursor=""
    for _ in range(100):
        data,next_cont,next_cursor=_post(session,token,api_id,body,cont,cursor)
        batch=data.get(key,[])
        if not isinstance(batch,list): raise TypeError(f"{api_id}: {key} 응답이 배열이 아닙니다.")
        rows.extend(batch)
        # Do not make another continuation request once the selected rank
        # range is fully present in the response pages already received.
        if max_items is not None and len(rows)>=max_items:
            return rows[:max_items]
        if next_cont!="Y" or not next_cursor: return rows
        cont,cursor=next_cont,next_cursor
        if REQUEST_DELAY>0: time.sleep(REQUEST_DELAY)
    raise RuntimeError(f"{api_id}: 100페이지 초과")

def collect_theme_scope(root:Path,scope:str)->dict[str,Any]:
    started=time.perf_counter()
    def mark(label, seconds, extra=""):
        print(f"[P2-TIMING] {label}={seconds:.3f}s {extra}".rstrip(), flush=True)
    limits={"T10":10,"T30":30,"T50":50,"ALL":None}
    if scope not in limits: raise ValueError("분석 범위는 T10/T30/T50/ALL 중 하나여야 합니다.")
    session=requests.Session(); t=time.perf_counter(); token=_token(session,root); mark("theme_token",time.perf_counter()-t)
    rank_limit=limits[scope]
    t=time.perf_counter(); groups=_pages(session,token,GROUP_API_ID,GROUP_BODY,"thema_grp",max_items=rank_limit); mark("theme_rank_ka90001",time.perf_counter()-t,f"rows={len(groups)} scope={scope}")
    if not groups: raise RuntimeError("키움 테마 순위 조회 결과가 0건입니다.")
    # API ordering is preserved: ka90001 response order defines the current theme rank.
    selected=groups  # already limited to the requested rank window by _pages()
    themes=[]; failures=[]; constituent_started=time.perf_counter(); constituent_calls=0
    for index,group in enumerate(selected,1):
        code=str(group.get("thema_grp_cd","")).strip(); name=str(group.get("thema_nm","")).strip()
        if not code: failures.append({"code":"","name":name,"error":"테마 코드 누락"}); continue
        body={"date_tp":"2","thema_grp_cd":code,"stex_tp":"1"}
        try:
            members=_pages(session,token,DETAIL_API_ID,body,"thema_comp_stk"); constituent_calls+=1
            clean=[]; seen=set()
            for m in members:
                stock=str(m.get("stk_cd","")).strip().zfill(6)
                if not stock.strip("0") or stock in seen: continue
                seen.add(stock); clean.append({"code":stock,"name":str(m.get("stk_nm", "")).strip()})
            themes.append({"code":code,"name":name,"members":clean,"source_rank":index})
        except Exception as exc: failures.append({"code":code,"name":name,"error":str(exc)})
        if index<len(selected) and REQUEST_DELAY>0: time.sleep(REQUEST_DELAY)
    if failures: raise RuntimeError(f"테마 구성종목 조회 실패 {len(failures)}건: "+"; ".join(f"{x['name']}({x['code']}): {x['error']}" for x in failures[:5]))
    if not themes: raise RuntimeError("선택한 범위에서 테마 구성종목을 확보하지 못했습니다.")
    mark("theme_constituents_ka90002",time.perf_counter()-constituent_started,f"themes={constituent_calls} stocks={sum(len(x['members']) for x in themes)}")
    mark("theme_scope_total",time.perf_counter()-started)
    return {"themes":themes,"rank_collected_count":len(groups),"rank_pages_limited":rank_limit is not None,"selected_theme_count":len(themes),"scope":scope}
