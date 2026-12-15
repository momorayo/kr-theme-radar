#!/usr/bin/env python3
"""Normalize Kiwoom theme-group membership CSV without mutating raw source data."""
from __future__ import annotations
import argparse, json
from pathlib import Path
import pandas as pd

PRICE_SIGNED_FIELDS = ["cur_prc", "pred_pre", "sel_bid", "buy_bid"]

def main():
    p = argparse.ArgumentParser()
    p.add_argument("input_csv", help="Original theme_group_members_*.csv")
    p.add_argument("--output-dir", default="data/processed")
    args = p.parse_args()
    src = Path(args.input_csv)
    out = Path(args.output_dir); out.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(src, dtype={"thema_grp_cd":"string", "stk_cd":"string"}, encoding="utf-8-sig")
    required = {"thema_grp_cd","thema_nm","stk_cd","stk_nm"}
    missing = sorted(required - set(df.columns))
    if missing: raise ValueError(f"필수 컬럼 누락: {missing}")
    raw_rows = len(df)
    duplicate_mask = df.duplicated(["thema_grp_cd","stk_cd"], keep="first")
    clean = df.loc[~duplicate_mask].copy()
    for col in PRICE_SIGNED_FIELDS:
        if col in clean.columns:
            clean[f"{col}_abs_candidate"] = pd.to_numeric(clean[col], errors="coerce").abs()
    clean["duplicate_pair_removed"] = False
    stem = src.stem.replace("theme_group_members_", "")
    clean.to_csv(out / f"theme_group_members_normalized_{stem}.csv", index=False, encoding="utf-8-sig")
    groups = (clean.groupby(["thema_grp_cd","thema_nm"], dropna=False)
              .agg(member_count=("stk_cd","nunique")).reset_index()
              .sort_values(["member_count","thema_nm"], ascending=[False,True]))
    groups.to_csv(out / f"theme_group_summary_{stem}.csv", index=False, encoding="utf-8-sig")
    stocks = (clean.groupby(["stk_cd","stk_nm"], dropna=False)
              .agg(theme_count=("thema_grp_cd","nunique"),
                   theme_codes=("thema_grp_cd", lambda x:";".join(sorted(set(x.astype(str))))),
                   theme_names=("thema_nm", lambda x:";".join(dict.fromkeys(x.astype(str)))))
              .reset_index().sort_values(["theme_count","stk_cd"], ascending=[False,True]))
    stocks.to_csv(out / f"theme_stock_membership_{stem}.csv", index=False, encoding="utf-8-sig")
    negative = {c:int((pd.to_numeric(df[c], errors="coerce") < 0).sum())
                for c in ["cur_prc","pred_pre","sel_bid","buy_bid","flu_rt","dt_prft_rt_n"] if c in df}
    report = {
      "raw_rows":raw_rows, "normalized_rows":len(clean),
      "unique_theme_groups":int(df.thema_grp_cd.nunique()),
      "unique_stocks":int(df.stk_cd.nunique()),
      "duplicate_theme_stock_pairs_removed":int(duplicate_mask.sum()),
      "missing_values_by_column":{k:int(v) for k,v in df.isna().sum().items()},
      "negative_value_counts":negative,
      "price_sign_handling":"원본 부호 유지. *_abs_candidate는 참고용이며 공식 부호 규칙 확인 전 기준 가격으로 사용 금지."
    }
    (out / f"theme_group_data_quality_{stem}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__": main()
