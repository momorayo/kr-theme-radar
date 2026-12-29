\
#!/usr/bin/env python3
"""Conservative Kiwoom ka90002 sign normalizer. Raw source is never modified."""
from pathlib import Path
import argparse
import pandas as pd

SIG = {1:"LIMIT_UP", 2:"UP", 3:"FLAT", 4:"LIMIT_DOWN", 5:"DOWN"}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input_csv")
    ap.add_argument("--output", default=None)
    args = ap.parse_args()
    src = Path(args.input_csv)
    df = pd.read_csv(src, dtype={"thema_grp_cd":"string", "stk_cd":"string"}, encoding="utf-8-sig")
    required = {"thema_grp_cd","thema_nm","stk_cd","stk_nm","cur_prc","flu_sig","pred_pre","flu_rt","sel_bid","buy_bid","dt_prft_rt_n"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"필수 컬럼 누락: {missing}")
    df = df.drop_duplicates(["thema_grp_cd","stk_cd"], keep="first").copy()
    for c in ["cur_prc","flu_sig","pred_pre","flu_rt","sel_bid","buy_bid","dt_prft_rt_n"]:
        df[c+"_raw"] = pd.to_numeric(df[c], errors="coerce")
    for c in ["cur_prc","sel_bid","buy_bid"]:
        df[c+"_abs"] = df[c+"_raw"].abs()
    df["direction_code"] = df["flu_sig_raw"].astype("Int64")
    df["direction"] = df["direction_code"].map(SIG)
    df["change_amount_signed"] = df["pred_pre_raw"]
    df["change_pct_signed"] = df["flu_rt_raw"]
    df["period_return_pct_signed"] = df["dt_prft_rt_n_raw"]
    out = Path(args.output) if args.output else src.with_name(src.stem+"_canonical.csv")
    df.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"완료: {len(df)}행 -> {out}")
    print("주의: sel_bid/buy_bid 부호 및 dt_prft_rt_n 기간 정의는 공식 ka90002 상세 명세 확인 전 미확정.")

if __name__ == "__main__":
    main()
