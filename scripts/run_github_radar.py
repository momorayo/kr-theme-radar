from __future__ import annotations
import json, sys, traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
DATA = DOCS / "data"
sys.path.insert(0, str(ROOT / "project2" / "scripts"))
from analyzer import analyze

def main():
    scopes = [x.strip().upper() for x in (sys.argv[1] if len(sys.argv) > 1 else "T10,T30,T50").split(",") if x.strip()]
    allowed = {"T10", "T30", "T50"}
    if not scopes or any(x not in allowed for x in scopes):
        raise SystemExit("scopes must be a comma-separated subset of T10,T30,T50")
    DATA.mkdir(parents=True, exist_ok=True)
    summary = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "success",
        "scopes": {},
    }
    for scope in scopes:
        print(f"[GITHUB-RADAR] START {scope}", flush=True)
        result = analyze(scope)
        path = DATA / f"{scope.lower()}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        summary["scopes"][scope] = {
            "generated_at": result.get("generated_at"),
            "theme_count": result.get("theme_count"),
            "unique_stock_count": result.get("unique_stock_count"),
            "quote_success_count": result.get("quote_success_count"),
            "quote_failure_count": result.get("quote_failure_count"),
        }
        print(f"[GITHUB-RADAR] DONE {scope}: themes={result.get('theme_count')} stocks={result.get('unique_stock_count')}", flush=True)
    (DATA / "latest.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[GITHUB-RADAR] ALL DONE", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise
