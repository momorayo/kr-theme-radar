#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
KR Theme Rotation Engine v0.1
Builds a reproducible, single-snapshot theme dashboard from Kiwoom ka90002
canonical membership data and KRX name-audit data.

Important:
- Uses stock code as the primary key; names are display/alias attributes.
- Never infers institutional/foreign flows or trading value from volume.
- Does not use dt_prft_rt_n because its period semantics are not verified.
- Snapshot-only labels are descriptive, not time-series rotation transitions.
- Input files are read-only. Outputs are written to data/processed/rotation_engine.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data"
DEFAULT_CANONICAL_DIR = DEFAULT_DATA / "processed" / "kiwoom_theme_group"
DEFAULT_OUTPUT_DIR = DEFAULT_DATA / "processed" / "rotation_engine"

def norm_code(value) -> str:
    s = str(value or "").strip()
    s = s.upper()
    m = re.search(r"(?<![0-9A-Z])([0-9A-Z]{6})(?![0-9A-Z])", s)
    if m:
        return m.group(1)
    m = re.search(r"(?<!\d)(\d{1,5})(?!\d)", s)
    return m.group(1).zfill(6) if m else ""

def latest_file(folder: Path, pattern: str) -> Path:
    files = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise FileNotFoundError(f"입력 파일을 찾을 수 없습니다: {folder / pattern}")
    return files[0]

def numeric(series):
    return pd.to_numeric(series.astype(str).str.replace(",", "", regex=False), errors="coerce")

def safe_mean(series):
    s = numeric(series).dropna()
    return round(float(s.mean()), 6) if len(s) else None

def safe_median(series):
    s = numeric(series).dropna()
    return round(float(s.median()), 6) if len(s) else None

def classify_snapshot(mean_return, breadth):
    """Single-day descriptive state only; not a rotation transition."""
    if pd.isna(mean_return) or pd.isna(breadth):
        return "INSUFFICIENT_DATA"
    if mean_return > 0 and breadth >= 0.60:
        return "POSITIVE_BROAD"
    if mean_return > 0 and breadth < 0.60:
        return "POSITIVE_NARROW"
    if mean_return < 0 and breadth <= 0.40:
        return "NEGATIVE_BROAD"
    if mean_return < 0 and breadth > 0.40:
        return "NEGATIVE_NARROW"
    return "FLAT_MIXED"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--canonical", type=Path, default=None)
    ap.add_argument("--name-audit", type=Path, default=None)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = ap.parse_args()

    canonical_path = args.canonical or latest_file(
        args.data_dir / "processed" / "kiwoom_theme_group",
        "theme_group_members_canonical_*.csv"
    )
    audit_path = args.name_audit or latest_file(
        args.data_dir / "processed" / "kiwoom_theme_group",
        "krx_master_name_audit_*.csv"
    )

    df = pd.read_csv(canonical_path, dtype=str, encoding="utf-8-sig")
    audit = pd.read_csv(audit_path, dtype=str, encoding="utf-8-sig")

    required = {"thema_grp_cd", "thema_nm", "stk_cd", "stk_nm", "direction", "change_pct_signed", "acc_trde_qty"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"정규화 파일 필수 컬럼 누락: {missing}")

    # Normalize identifiers without changing source names.
    df["theme_code"] = df["thema_grp_cd"].astype(str).str.strip()
    df["stock_code"] = df["stk_cd"].map(norm_code)
    df["theme_name"] = df["thema_nm"].astype(str)
    df["kiwoom_name"] = df["stk_nm"].astype(str)
    df["daily_return_pct"] = numeric(df["change_pct_signed"])
    df["volume"] = numeric(df["acc_trde_qty"])
    df["direction"] = df["direction"].fillna("").astype(str).str.upper()

    # Preserve one record per theme-stock pair; exact duplicates are not counted twice.
    before = len(df)
    df = df.drop_duplicates(subset=["theme_code", "stock_code"], keep="first").copy()
    duplicates_removed = before - len(df)

    # Stock master: KRX code is the primary key. Do not auto-rewrite names.
    audit = audit.copy()
    audit["stock_code"] = audit["stock_code"].map(norm_code)
    audit = audit.drop_duplicates(subset=["stock_code"], keep="first")
    master_cols = [
        "stock_code", "kiwoom_name", "krx_name", "market",
        "match_status", "name_difference_class", "review_note"
    ]
    for c in master_cols:
        if c not in audit.columns:
            audit[c] = ""
    stock_master = audit[master_cols].copy()
    stock_master["name_alias_review_required"] = (
        (stock_master["match_status"] != "MATCHED") |
        (stock_master["name_difference_class"].fillna("") != "완전 일치")
    )
    stock_master["identity_rule"] = "stock_code"
    stock_master = stock_master.sort_values("stock_code")

    # Explicit alias-review queue. This is not an auto-approved alias dictionary.
    alias_review = stock_master.loc[
        stock_master["name_alias_review_required"],
        ["stock_code", "kiwoom_name", "krx_name", "market",
         "name_difference_class", "match_status", "review_note"]
    ].copy()
    alias_review["alias_status"] = "REVIEW_REQUIRED"
    alias_review["auto_merge_allowed"] = False

    # Theme metrics available from this one snapshot.
    metrics = []
    for (theme_code, theme_name), g in df.groupby(["theme_code", "theme_name"], dropna=False):
        n = len(g)
        up = int((g["direction"] == "UP").sum())
        down = int((g["direction"] == "DOWN").sum())
        flat = int((g["direction"] == "FLAT").sum())
        unknown = n - up - down - flat
        returns = g["daily_return_pct"].dropna()
        mean_ret = float(returns.mean()) if len(returns) else float("nan")
        median_ret = float(returns.median()) if len(returns) else float("nan")
        breadth = up / n if n else float("nan")
        vol = g["volume"].dropna()
        metrics.append({
            "theme_code": theme_code,
            "theme_name": theme_name,
            "member_count": n,
            "return_data_count": int(len(returns)),
            "up_count": up,
            "down_count": down,
            "flat_count": flat,
            "unknown_direction_count": unknown,
            "up_breadth_pct": round(100 * breadth, 2) if n else None,
            "equal_weight_daily_return_pct": round(mean_ret, 4) if len(returns) else None,
            "median_daily_return_pct": round(median_ret, 4) if len(returns) else None,
            "volume_data_count": int(len(vol)),
            "total_volume_shares": int(vol.sum()) if len(vol) else None,
            "median_volume_shares": round(float(vol.median()), 2) if len(vol) else None,
            "snapshot_state": classify_snapshot(mean_ret, breadth),
            "trading_value": None,
            "foreign_net_flow": None,
            "institution_net_flow": None,
            "relative_strength_vs_kospi": None,
            "relative_strength_vs_kosdaq": None,
            "new_20d_high_count": None,
            "new_52w_high_count": None,
            "time_series_rotation_label": None,
            "data_status": "SNAPSHOT_ONLY",
        })

    theme_metrics = pd.DataFrame(metrics)
    theme_metrics["return_rank"] = theme_metrics["equal_weight_daily_return_pct"].rank(
        ascending=False, method="min"
    ).astype("Int64")
    theme_metrics["breadth_rank"] = theme_metrics["up_breadth_pct"].rank(
        ascending=False, method="min"
    ).astype("Int64")
    theme_metrics["volume_rank"] = theme_metrics["total_volume_shares"].rank(
        ascending=False, method="min"
    ).astype("Int64")
    theme_metrics = theme_metrics.sort_values(
        ["return_rank", "breadth_rank", "theme_code"], na_position="last"
    )

    # Stock-theme mapping with all memberships; no forced one-theme assignment.
    mapping = df[[
        "theme_code", "theme_name", "stock_code", "kiwoom_name",
        "direction", "daily_return_pct", "volume"
    ]].sort_values(["stock_code", "theme_code"])

    # Per-stock membership summary.
    stock_membership = (
        mapping.groupby(["stock_code", "kiwoom_name"], dropna=False)
        .agg(theme_count=("theme_code", "nunique"),
             theme_codes=("theme_code", lambda s: ";".join(sorted(set(s)))),
             theme_names=("theme_name", lambda s: ";".join(dict.fromkeys(s))))
        .reset_index()
        .sort_values("stock_code")
    )

    # Metadata and strict caveats.
    source_stamp_match = re.search(r"(\d{8}_\d{6})", canonical_path.name)
    source_stamp = source_stamp_match.group(1) if source_stamp_match else None
    summary = {
        "engine_version": "0.1.0",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_snapshot": source_stamp,
        "canonical_input": str(canonical_path),
        "name_audit_input": str(audit_path),
        "raw_canonical_rows": before,
        "deduplicated_theme_stock_pairs": len(df),
        "duplicate_pairs_removed": duplicates_removed,
        "unique_themes": int(df["theme_code"].nunique()),
        "unique_stocks": int(df["stock_code"].nunique()),
        "theme_metrics_rows": len(theme_metrics),
        "stock_master_rows": len(stock_master),
        "alias_review_rows": len(alias_review),
        "principles": [
            "종목코드를 기본 식별자로 사용",
            "키움 종목명과 KRX 공식 종목명을 덮어쓰지 않고 별도 보존",
            "별칭은 자동 승인하지 않고 검토 대기열로 관리",
            "한 종목의 복수 테마 소속을 모두 보존",
            "거래량을 거래대금이나 자금 유입으로 표현하지 않음",
            "dt_prft_rt_n은 기간 정의 검증 전까지 로테이션 수익률 계산에서 제외",
            "단일 스냅샷 상태는 시계열 로테이션 전환 라벨과 구분"
        ],
        "not_available_yet": [
            "5일 평균 거래대금 및 거래대금 확장률",
            "외국인 순매수 및 기관 순매수",
            "KOSPI/KOSDAQ 대비 상대강도",
            "20일/52주 신고가·신저가",
            "NEW_RISING, LEADING, BROADENING, COOLING 등의 시계열 전환 판정"
        ]
    }

    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    theme_metrics.to_csv(out / "theme_snapshot_metrics_v0_1.csv", index=False, encoding="utf-8-sig")
    stock_master.to_csv(out / "stock_master_v0_1.csv", index=False, encoding="utf-8-sig")
    alias_review.to_csv(out / "stock_alias_review_queue_v0_1.csv", index=False, encoding="utf-8-sig")
    mapping.to_csv(out / "stock_theme_mapping_v0_1.csv", index=False, encoding="utf-8-sig")
    stock_membership.to_csv(out / "stock_membership_summary_v0_1.csv", index=False, encoding="utf-8-sig")
    (out / "rotation_engine_summary_v0_1.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n출력 폴더: {out}")

if __name__ == "__main__":
    main()
