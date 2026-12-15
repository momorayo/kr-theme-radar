from __future__ import annotations
import csv, json, math, statistics, time
from datetime import datetime
from pathlib import Path
from quote_collector import collect_quotes
from theme_scope_collector import collect_theme_scope

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "processed"
RESULT_DIR = OUT / "theme_performance"

def read_rows(path: Path):
    with path.open("r", newline="", encoding="utf-8-sig") as fp:
        return list(csv.DictReader(fp))

def find_theme_master():
    """P1 is used only as a theme/constituent dictionary; quote columns are ignored."""
    active = OUT / "theme_members_active.csv"
    if active.exists(): return active, "active_master"
    files = sorted(OUT.glob("theme_group_members_*.csv"), key=lambda p:p.stat().st_mtime, reverse=True)
    if files: return files[0], "archive_master"
    raise FileNotFoundError("테마 사전이 없습니다. P1에서 테마·구성 종목 마스터를 최초 1회 준비해야 합니다.")

def to_float(value):
    try:
        s=str(value or "").strip().replace(",","").replace("%","")
        if not s:return None
        n=float(s)
        return n if math.isfinite(n) else None
    except (TypeError,ValueError): return None

def analyze(scope="T10"):
    total_started=time.perf_counter()
    # Each button press obtains a fresh ka90001 ranking and ka90002 constituents.
    stage=time.perf_counter(); scope_result=collect_theme_scope(ROOT,scope); print(f"[P2-TIMING] theme_scope_returned={time.perf_counter()-stage:.3f}s",flush=True)
    themes={}; unique={}; duplicate_pairs=0
    for theme in scope_result["themes"]:
        tc=theme["code"]
        item={"code":tc,"name":theme["name"],"members":[],"source_rank":theme["source_rank"]}
        for member in theme["members"]:
            sc=member["code"]
            item["members"].append({"code":sc,"name":member["name"]})
            unique.setdefault(sc,member["name"])
        themes[tc]=item
    if not unique: raise ValueError("선택한 테마 범위에 유효한 구성 종목이 없습니다.")

    # Independent P2 quote collection: never read P1's cur_prc/flu_rt fields.
    stage=time.perf_counter(); quote_result=collect_quotes(unique); print(f"[P2-TIMING] quote_stage_returned={time.perf_counter()-stage:.3f}s",flush=True)
    quotes=quote_result["quotes"]
    if not quotes: raise RuntimeError("키움 시세 조회 결과가 없습니다. 인증·API 응답을 확인하세요.")
    invalid_returns=0; results=[]
    for theme in themes.values():
        members=[]
        for item in theme["members"]:
            q=quotes.get(item["code"],{})
            ret=to_float(q.get("flu_rt")); price=str(q.get("cur_prc","")).strip()
            volume=to_float(q.get("trde_qty"))
            if ret is None: invalid_returns+=1
            members.append({"code":item["code"],"name":q.get("stk_nm") or item["name"],"return_pct":ret,"price":price,"volume":volume,"quote_status":q.get("status","missing")})
        valid=[m for m in members if m["return_pct"] is not None]
        ups=[m for m in valid if m["return_pct"]>0]; downs=[m for m in valid if m["return_pct"]<0]; flats=[m for m in valid if m["return_pct"]==0]
        vals=[m["return_pct"] for m in valid]; n=len(valid)
        results.append({"code":theme["code"],"name":theme["name"],"source_rank":theme["source_rank"],"member_count":len(members),"valid_count":n,"invalid_count":len(members)-n,"up_count":len(ups),"down_count":len(downs),"flat_count":len(flats),"up_ratio":len(ups)/n*100 if n else None,"mean_return":statistics.fmean(vals) if vals else None,"median_return":statistics.median(vals) if vals else None,"best_stock":max(valid,key=lambda m:m["return_pct"]) if valid else None,"worst_stock":min(valid,key=lambda m:m["return_pct"]) if valid else None,"members":members})
    calc_started=time.perf_counter()
    ranked=sorted(results,key=lambda x:(x["mean_return"] is None,-(x["mean_return"] or 0),-(x["up_ratio"] or 0),x["name"]))
    for i,item in enumerate(ranked,1): item["return_rank"]=i
    breadth=sorted(results,key=lambda x:(x["up_ratio"] is None,-(x["up_ratio"] or 0),-(x["mean_return"] or 0),x["name"]))
    for i,item in enumerate(breadth,1): item["breadth_rank"]=i
    RESULT_DIR.mkdir(parents=True,exist_ok=True); run_id=datetime.now().strftime("%Y%m%d_%H%M%S")
    fields=["return_rank","breadth_rank","source_rank","code","name","member_count","valid_count","invalid_count","up_count","down_count","flat_count","up_ratio","mean_return","median_return","best_stock_code","best_stock_name","best_stock_return","worst_stock_code","worst_stock_name","worst_stock_return"]
    csv_path=RESULT_DIR/f"theme_performance_{run_id}.csv"
    with csv_path.open("w",newline="",encoding="utf-8-sig") as fp:
        w=csv.DictWriter(fp,fieldnames=fields); w.writeheader()
        for x in ranked:
            b=x["best_stock"] or {}; z=x["worst_stock"] or {}
            w.writerow({"return_rank":x["return_rank"],"breadth_rank":x["breadth_rank"],"source_rank":x["source_rank"],"code":x["code"],"name":x["name"],"member_count":x["member_count"],"valid_count":x["valid_count"],"invalid_count":x["invalid_count"],"up_count":x["up_count"],"down_count":x["down_count"],"flat_count":x["flat_count"],"up_ratio":"" if x["up_ratio"] is None else round(x["up_ratio"],4),"mean_return":"" if x["mean_return"] is None else round(x["mean_return"],4),"median_return":"" if x["median_return"] is None else round(x["median_return"],4),"best_stock_code":b.get("code",""),"best_stock_name":b.get("name",""),"best_stock_return":b.get("return_pct",""),"worst_stock_code":z.get("code",""),"worst_stock_name":z.get("name",""),"worst_stock_return":z.get("return_pct","")})
    print(f"[P2-TIMING] analysis_calculation_and_csv={time.perf_counter()-calc_started:.3f}s",flush=True)
    print(f"[P2-TIMING] ANALYZER_TOTAL={time.perf_counter()-total_started:.3f}s scope={scope} themes={len(results)} unique_stocks={len(unique)}",flush=True)
    return {"generated_at":datetime.now().astimezone().isoformat(timespec="seconds"),"scope":scope,"theme_rank_source":"Kiwoom ka90001 response order","rank_collected_count":scope_result["rank_collected_count"],"source_file":"Kiwoom ka90001 + ka90002 (실시간 테마·구성종목)","source_type":"live_kiwoom_theme_scope","quote_source":"Kiwoom REST API ka10001 (P2 direct)","quote_collected_at":quote_result["collected_at"],"quote_success_count":quote_result["success_count"],"quote_failure_count":quote_result["failure_count"],"theme_count":len(results),"selected_theme_count":len(results),"membership_count":sum(x["member_count"] for x in results),"unique_stock_count":len(unique),"duplicate_pairs_removed":duplicate_pairs,"invalid_return_count":invalid_returns,"ranking_method":"표 내부 성과순위: P2 직접 수집한 ka10001 flu_rt의 구성 종목 단순 산술평균 내림차순. 동률이면 상승 비율 내림차순. 분석 대상 테마 범위는 ka90001 응답 순위 기준.","return_field":"flu_rt","themes":ranked,"csv_file":str(csv_path.relative_to(ROOT)) if csv_path.is_relative_to(ROOT) else csv_path.name}
