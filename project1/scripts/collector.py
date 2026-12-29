from __future__ import annotations
import re
import csv, json, os
from datetime import datetime
from pathlib import Path
from typing import Any
from toss_client import TossClient

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "toss"
OUT = ROOT / "data" / "processed" / "toss"
ACTIVE = OUT / "toss_theme_members_active.csv"
FIELDS = ["thema_grp_cd","thema_nm","stk_cd","stk_nm","market","parent_sector_id"]

def _first_list(payload: dict[str, Any], keys: tuple[str,...]) -> list[dict[str,Any]]:
    for key in keys:
        value=payload.get(key)
        if isinstance(value,list):
            return [x for x in value if isinstance(x,dict)]
    for value in payload.values():
        if isinstance(value,dict):
            got=_first_list(value,keys)
            if got:return got
    return []

def normalize_sector_rows(sectors: list[dict[str,Any]], members_by_id: dict[str,list[dict[str,Any]]]):
    rows=[]
    for sector in sectors:
        sid=str(sector.get("sectorId") or sector.get("sector_id") or sector.get("id") or "").strip()
        name=str(sector.get("sectorName") or sector.get("sector_name") or sector.get("name") or "").strip()
        if not sid or not name: continue
        parent=sector.get("parentSectorId",sector.get("parent_sector_id"))
        members=members_by_id.get(sid,[])
        if not members:
            # Keep empty sectors visible in the master; blank stock fields are intentional.
            rows.append({"thema_grp_cd":sid,"thema_nm":name,"stk_cd":"","stk_nm":"",
                         "market":None,"parent_sector_id":parent})
        for stock in members:
            symbol=str(stock.get("symbol") or stock.get("stockCode") or stock.get("code") or "").strip().upper()
            if symbol.isdigit() and len(symbol) <= 6:
                symbol = symbol.zfill(6)
            elif not re.fullmatch(r"[0-9A-Z]{6}", symbol):
                symbol = ""
            stock_name=str(stock.get("stockName") or stock.get("name") or "").strip()
            if symbol.strip("0") and stock_name:
                rows.append({"thema_grp_cd":sid,"thema_nm":name,"stk_cd":symbol,"stk_nm":stock_name,
                             "market":stock.get("market"),"parent_sector_id":parent})
    return rows

def write_master(rows: list[dict[str,Any]], run_id: str):
    OUT.mkdir(parents=True,exist_ok=True); RAW.mkdir(parents=True,exist_ok=True)
    tmp=ACTIVE.with_suffix(".csv.tmp")
    with tmp.open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=FIELDS);w.writeheader();w.writerows(rows)
    os.replace(tmp,ACTIVE)
    with (OUT/f"toss_theme_members_{run_id}.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=FIELDS);w.writeheader();w.writerows(rows)
    return ACTIVE

def collect(progress_callback=None):
    client=TossClient(); run_id=datetime.now().strftime("%Y%m%d_%H%M%S")
    RAW.mkdir(parents=True,exist_ok=True)
    sector_payload=client.sectors()
    (RAW/f"sectors_{run_id}.json").write_text(json.dumps(sector_payload,ensure_ascii=False,indent=2),encoding="utf-8")
    sectors=_first_list(sector_payload,("sectors","items","data"))
    if not sectors: raise RuntimeError("토스 sectors 응답에서 테마 배열을 찾지 못했습니다. 원본 응답을 보존했습니다.")
    members_by_id={}; errors=[]
    for i,sector in enumerate(sectors,1):
        sid=str(sector.get("sectorId") or sector.get("sector_id") or sector.get("id") or "").strip()
        if not sid: errors.append({"sector":sector,"error":"sector id missing"});continue
        try:
            payload=client.sector_stocks(sid)
            (RAW/f"sector_{sid}_stocks_{run_id}.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
            members_by_id[sid]=_first_list(payload,("stocks","items","data","sectorStocks"))
            if progress_callback: progress_callback(f"토스 테마 구성종목 수집 {i}/{len(sectors)}",i,len(sectors))
        except Exception as exc: errors.append({"sector_id":sid,"error":str(exc)})
    if errors:
        raise RuntimeError(f"구성종목 조회 실패 {len(errors)}개. 기존 마스터는 유지합니다. 첫 오류: {errors[0]}")
    rows=normalize_sector_rows(sectors,members_by_id)
    if not rows: raise RuntimeError("토스 응답을 정규화한 결과가 0행입니다. 기존 마스터는 유지합니다.")
    path=write_master(rows,run_id)
    summary={"run_id":run_id,"sector_count":len(sectors),"theme_count":len(sectors),"membership_rows":len(rows),
             "unique_stocks":len({r['stk_cd'] for r in rows}),"empty_sectors":len(sectors)-len(members_by_id),
             "master_file":str(path.relative_to(ROOT))}
    (OUT/f"collection_{run_id}.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    return summary
