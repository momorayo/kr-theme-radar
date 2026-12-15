
import json
import csv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

json_file = BASE_DIR / "theme_response.json"
csv_file = BASE_DIR / "kiwoom_theme_master.csv"

with open(json_file, "r", encoding="utf-8") as f:
    data = json.load(f)

themes = data["list"]

with open(csv_file, "w", newline="", encoding="utf-8-sig") as f:
    writer = csv.DictWriter(
        f,
        fieldnames=["code", "name"]
    )
    writer.writeheader()
    writer.writerows(themes)

print(f"CSV 저장 완료!")
print(f"테마 개수: {len(themes)}개")
print(f"저장 위치: {csv_file}")
