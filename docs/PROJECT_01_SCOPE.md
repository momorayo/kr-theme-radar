# Project 01 — Theme Data Viewer

## Definition of Done
- [x] Read existing Kiwoom theme membership CSV
- [x] Display theme list and member stocks
- [x] Search themes by name/code
- [x] Search member stocks by name/code
- [x] Display code, Kiwoom name, current price, daily change %, volume
- [x] Display theme/member counts and collection timestamp
- [x] Add manual refresh using verified Kiwoom endpoints
- [x] Preserve raw response snapshots
- [x] Keep last good active dataset on partial refresh failure
- [x] Keep credentials outside package and never print token
- [x] Localhost-only HTTP server

## Data taxonomy
This project uses Kiwoom theme-group API `ka90001` and member API `ka90002` (142 groups in the verified 2026-12-09 snapshot).
The separate Kiwoom Infostock theme list API `ka10106` (263 items) is intentionally not merged into this viewer.

## Non-goals
No analytics, rotation classification, external publication, or scheduled refresh in Project 01.
