#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
KR Theme Radar: validate Kiwoom ka90002 raw data and compare unique theme stocks
against a locally downloaded KRX "전종목 기본정보" CSV.

- Reads raw JSON only; never edits source files.
- Writes diagnostic outputs under data/processed/kiwoom_theme_group.
- KRX CSV is optional for the first run. Put the downloaded KRX master CSV in:
  data/raw/krx_stock_master/
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
RAW_THEME = ROOT / "data" / "raw" / "kiwoom_theme_group" / "20261209_121812"
KRX_DIR = ROOT / "data" / "raw" / "krx_stock_master"
OUT_DIR = ROOT / "data" / "processed" / "kiwoom_theme_group"

def norm_code(value: object) -> str:
    s = str(value or "").strip()
    # Kiwoom stock codes can contain exchange suffixes; this comparison is
    # deliberately limited to the six-digit KRX equity code.
    m = re.search(r"(?<!\d)(\d{6})(?!\d)", s)
    return m.group(1) if m else ""

def signed_num(value: object):
    s = str(value or "").strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None

def sign(value: object) -> str:
    n = signed_num(value)
    if n is None:
        return "MISSING"
    if n > 0: return "POS"
    if n < 0: return "NEG"
    return "ZERO"

def load_json(path: Path):
    # UTF-8 BOM and ordinary UTF-8 both supported.
    return json.loads(path.read_text(encoding="utf-8-sig"))

def find_krx_csv():
    if not KRX_DIR.exists():
        return None
    files = sorted(KRX_DIR.glob("*.csv"), key=lambda x: x.stat().st_mtime, reverse=True)
    return files[0] if files else None

def read_csv_flexible(path: Path):
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            with path.open("r", encoding=enc, newline="") as f:
                sample = f.read(4096)
                f.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
                except csv.Error:
                    dialect = csv.excel
                return list(csv.DictReader(f, dialect=dialect))
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"CSV 인코딩을 판독할 수 없습니다: {path}")

def pick_col(headers, candidates):
    normalized = {re.sub(r"\s+", "", h).lower(): h for h in headers if h}
    for c in candidates:
        key = re.sub(r"\s+", "", c).lower()
        if key in normalized:
            return normalized[key]
    return None

def write_csv(path: Path, rows, fieldnames):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(RAW_THEME.glob("detail_*.json"))
    if not files:
        raise SystemExit(f"원본 JSON을 찾을 수 없습니다: {RAW_THEME}")

    raw_rows = []
    json_errors = []
    for fp in files:
        try:
            obj = load_json(fp)
            group = obj.get("group") or {}
            for r in obj.get("rows") or []:
                raw_rows.append({
                    "source_file": fp.name,
                    "theme_code": str(group.get("thema_grp_cd", "")),
                    "theme_name": str(group.get("thema_nm", "")),
                    "stock_code": norm_code(r.get("stk_cd")),
                    "stock_code_raw": r.get("stk_cd", ""),
                    "stock_name": r.get("stk_nm", ""),
                    "flu_sig": str(r.get("flu_sig", "")).strip(),
                    "cur_prc_raw": r.get("cur_prc", ""),
                    "pred_pre_raw": r.get("pred_pre", ""),
                    "flu_rt_raw": r.get("flu_rt", ""),
                    "sel_bid_raw": r.get("sel_bid", ""),
                    "sel_req": r.get("sel_req", ""),
                    "buy_bid_raw": r.get("buy_bid", ""),
                    "buy_req": r.get("buy_req", ""),
                    "dt_prft_rt_n_raw": r.get("dt_prft_rt_n", ""),
                    "cur_prc_abs": abs(signed_num(r.get("cur_prc")) or 0),
                    "pred_pre_abs": abs(signed_num(r.get("pred_pre")) or 0),
                    "flu_rt_abs": abs(signed_num(r.get("flu_rt")) or 0),
                    "sel_bid_abs": abs(signed_num(r.get("sel_bid")) or 0),
                    "buy_bid_abs": abs(signed_num(r.get("buy_bid")) or 0),
                    "dt_prft_rt_n_abs": abs(signed_num(r.get("dt_prft_rt_n")) or 0),
                    "cur_prc_sign": sign(r.get("cur_prc")),
                    "pred_pre_sign": sign(r.get("pred_pre")),
                    "flu_rt_sign": sign(r.get("flu_rt")),
                    "sel_bid_sign": sign(r.get("sel_bid")),
                    "buy_bid_sign": sign(r.get("buy_bid")),
                    "dt_prft_rt_n_sign": sign(r.get("dt_prft_rt_n")),
                    "sel_bid_minus_abs_cur": (
                        abs(signed_num(r.get("sel_bid"))) - abs(signed_num(r.get("cur_prc")))
                        if signed_num(r.get("sel_bid")) is not None and signed_num(r.get("cur_prc")) is not None else ""
                    ),
                    "buy_bid_minus_abs_cur": (
                        abs(signed_num(r.get("buy_bid"))) - abs(signed_num(r.get("cur_prc")))
                        if signed_num(r.get("buy_bid")) is not None and signed_num(r.get("cur_prc")) is not None else ""
                    ),
                })
        except Exception as e:
            json_errors.append({"file": fp.name, "error": str(e)})

    # Deduplicate stock-theme pairs only for the mapping output; raw rows remain intact.
    pair_seen = set()
    mapping_rows = []
    stock_theme = defaultdict(set)
    stock_names = defaultdict(Counter)
    for r in raw_rows:
        key = (r["theme_code"], r["stock_code"])
        if key not in pair_seen:
            pair_seen.add(key)
            mapping_rows.append({
                "theme_code": r["theme_code"],
                "theme_name": r["theme_name"],
                "stock_code": r["stock_code"],
                "stock_name": r["stock_name"],
                "source_file": r["source_file"],
            })
        if r["stock_code"]:
            stock_theme[r["stock_code"]].add(r["theme_code"])
            stock_names[r["stock_code"]][r["stock_name"]] += 1

    unique_stocks = []
    for code in sorted(stock_theme):
        names = stock_names[code]
        unique_stocks.append({
            "stock_code": code,
            "stock_name": names.most_common(1)[0][0] if names else "",
            "theme_count": len(stock_theme[code]),
            "theme_codes": ";".join(sorted(stock_theme[code])),
            "name_variants": ";".join(names.keys()),
        })

    # Sign diagnostics. Direction checks intentionally apply only to flu_sig 2/5.
    direction_stats = []
    for field in ("cur_prc", "pred_pre", "flu_rt", "sel_bid", "buy_bid"):
        compared = mismatch = 0
        for r in raw_rows:
            fs = r["flu_sig"]
            if fs not in ("2", "5"):
                continue
            sg = r[field + "_sign"]
            if sg == "MISSING":
                continue
            compared += 1
            expected = "POS" if fs == "2" else "NEG"
            mismatch += (sg != expected)
        direction_stats.append({
            "field": field, "compared_up_down": compared,
            "mismatch_up_down": mismatch,
            "match_rate_pct": round(100 * (compared - mismatch) / compared, 2) if compared else "",
            "note": "호가 필드는 방향 일치율을 의미 해석에 사용하지 않음" if field in ("sel_bid", "buy_bid") else ""
        })

    # Compare quote magnitudes against current-price magnitude; descriptive only.
    quote_stats = []
    for field in ("sel_bid", "buy_bid"):
        deltas = [r[field + "_minus_abs_cur"] for r in raw_rows if isinstance(r[field + "_minus_abs_cur"], (int, float))]
        quote_stats.append({
            "field": field,
            "rows_with_values": len(deltas),
            "equal_to_cur_abs": sum(x == 0 for x in deltas),
            "above_cur_abs": sum(x > 0 for x in deltas),
            "below_cur_abs": sum(x < 0 for x in deltas),
            "interpretation": "절댓값 가격 비교만 수행; 매도/매수 호가의 실제 유효성은 별도 시세시점 확인 필요"
        })

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    write_csv(OUT_DIR / f"ka90002_raw_rows_diagnostic_{stamp}.csv", raw_rows, list(raw_rows[0].keys()) if raw_rows else [])
    write_csv(OUT_DIR / f"ka90002_unique_stock_theme_mapping_{stamp}.csv", mapping_rows,
              ["theme_code","theme_name","stock_code","stock_name","source_file"])
    write_csv(OUT_DIR / f"ka90002_unique_stocks_for_krx_match_{stamp}.csv", unique_stocks,
              ["stock_code","stock_name","theme_count","theme_codes","name_variants"])
    write_csv(OUT_DIR / f"ka90002_direction_sign_check_{stamp}.csv", direction_stats,
              ["field","compared_up_down","mismatch_up_down","match_rate_pct","note"])
    write_csv(OUT_DIR / f"ka90002_quote_magnitude_check_{stamp}.csv", quote_stats,
              ["field","rows_with_values","equal_to_cur_abs","above_cur_abs","below_cur_abs","interpretation"])
    write_csv(OUT_DIR / f"ka90002_json_errors_{stamp}.csv", json_errors, ["file","error"])

    # Optional KRX security-master comparison.
    krx_file = find_krx_csv()
    krx_summary = {"krx_master_file": str(krx_file) if krx_file else None,
                   "comparison_status": "NOT_RUN_KRX_CSV_NOT_FOUND"}
    if krx_file:
        krx_rows = read_csv_flexible(krx_file)
        if krx_rows:
            headers = list(krx_rows[0].keys())
            code_col = pick_col(headers, ["종목코드", "단축코드", "표준코드", "ISU_SRT_CD", "isu_srt_cd"])
            name_col = pick_col(headers, ["종목명", "한글종목명", "한글 종목명", "ISU_ABBRV", "isu_abbrv"])
            market_col = pick_col(headers, ["시장구분", "시장", "MKT_NM", "mkt_nm"])
            if not code_col:
                krx_summary["comparison_status"] = "KRX_CSV_CODE_COLUMN_NOT_FOUND"
                krx_summary["headers"] = headers
            else:
                krx_map = {}
                for row in krx_rows:
                    code = norm_code(row.get(code_col))
                    if code:
                        krx_map[code] = {
                            "krx_name": str(row.get(name_col, "")) if name_col else "",
                            "market": str(row.get(market_col, "")) if market_col else "",
                        }
                matched, unmatched = [], []
                for s in unique_stocks:
                    k = krx_map.get(s["stock_code"])
                    rec = {
                        "stock_code": s["stock_code"], "kiwoom_name": s["stock_name"],
                        "theme_count": s["theme_count"],
                        "krx_name": k["krx_name"] if k else "",
                        "market": k["market"] if k else "",
                        "match_status": "MATCHED" if k else "NOT_FOUND_IN_KRX_MASTER",
                        "name_match": (s["stock_name"] == k["krx_name"]) if k and k["krx_name"] else "",
                    }
                    (matched if k else unmatched).append(rec)
                compare = matched + unmatched
                write_csv(OUT_DIR / f"krx_master_crosscheck_{stamp}.csv", compare,
                          ["stock_code","kiwoom_name","theme_count","krx_name","market","match_status","name_match"])
                krx_summary.update({
                    "comparison_status": "COMPLETED",
                    "krx_rows": len(krx_rows),
                    "krx_unique_codes": len(krx_map),
                    "theme_unique_stocks": len(unique_stocks),
                    "matched": len(matched),
                    "not_found": len(unmatched),
                    "name_mismatch_count": sum(1 for x in matched if x["name_match"] is False),
                    "code_column": code_col, "name_column": name_col, "market_column": market_col,
                })

    summary = {
        "created_at_local": datetime.now().astimezone().isoformat(timespec="seconds"),
        "raw_json_files": len(files),
        "json_errors": len(json_errors),
        "raw_membership_rows": len(raw_rows),
        "unique_theme_stock_pairs": len(mapping_rows),
        "unique_stock_codes": len(unique_stocks),
        "direction_code_counts": dict(Counter(r["flu_sig"] for r in raw_rows)),
        "direction_sign_check": direction_stats,
        "quote_abs_price_check": quote_stats,
        "krx_crosscheck": krx_summary,
        "important_limitations": [
            "sel_bid/buy_bid 부호는 flu_sig의 방향과 비교해 의미를 추정하지 않음",
            "호가값은 현재가와 동일 시점이라는 보장이 없으므로 절댓값 비교는 진단일 뿐",
            "KRX CSV가 없으면 KRX 종목 마스터 대조는 실행되지 않음",
            "원본 JSON은 수정하지 않음"
        ]
    }
    (OUT_DIR / f"theme_source_validation_summary_{stamp}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n출력 폴더: {OUT_DIR}")

if __name__ == "__main__":
    main()
