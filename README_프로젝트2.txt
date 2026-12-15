# Project 02 — KR Theme Performance Analyzer

## Install
1. Extract the ZIP contents into the existing `F:\정리 폴더\개발\kr-theme-radar` project root. Merge folders; do not delete Project 1.
2. Run `run_project2.bat`.
3. Browser opens `http://127.0.0.1:8766`.

## Requirements
- Windows and Python 3.12
- No additional Python packages required.
- Project 1 must have collected data at least once.

## Data source priority
1. `data/processed/theme_members_active.csv` (latest successful Project 1 collection)
2. Otherwise the newest `data/processed/theme_group_members_*.csv` archive.

Project 2 does not call Kiwoom API itself. It analyzes the latest successfully activated Project 1 data. Refresh data in Project 1 first, then click “최신 데이터로 재분석”.

## Metrics
- Daily return field: `flu_rt` (Kiwoom theme member API field; sign convention was separately validated)
- Per-theme arithmetic mean and median of valid constituent returns
- Advancers / decliners / unchanged counts
- Advancer ratio = advancers / valid return observations
- Best and worst constituent
- Duplicate (theme code, stock code) pairs removed from calculations

A stock in multiple themes is counted once in each relevant theme, because the unit of analysis is the theme-stock membership.

## Outputs
- Web dashboard on localhost port 8766
- Timestamped CSV in `data/processed/theme_performance/`
- Project 1 files and port 8765 remain unchanged.

## Interpretation caveat
This is a price-performance and breadth screen. It does not measure actual money inflow, foreign/institutional net buying, or market-cap-weighted returns. Arithmetic mean weights each constituent equally. Do not compare it as if it were a cap-weighted index.

## Troubleshooting
- No data: run Project 1 and successfully collect data first.
- Port 8766 in use: close the other local process using that port, then retry.
