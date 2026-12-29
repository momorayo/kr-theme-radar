from __future__ import annotations
import json
from pathlib import Path
from typing import Any

class ThemeDictionary:
    """Read-only loader for candidate theme search terms. No network or DB writes."""
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.payload: dict[str, Any] = {}
        self.by_code: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("themes"), list):
            raise ValueError("테마 키워드 사전 구조가 올바르지 않습니다.")
        by_code = {}
        for item in payload["themes"]:
            if not isinstance(item, dict) or item.get("theme_code") is None:
                continue
            code = str(item["theme_code"])
            if code in by_code:
                raise ValueError(f"중복 테마 코드: {code}")
            by_code[code] = item
        self.payload, self.by_code = payload, by_code

    def get(self, code: str | int) -> dict[str, Any] | None:
        return self.by_code.get(str(code))

    def terms(self, code: str | int) -> list[str]:
        raw = (self.get(code) or {}).get("theme_search_terms", [])
        if not isinstance(raw, list): return []
        return list(dict.fromkeys(str(x).strip() for x in raw if isinstance(x, str) and x.strip()))

    def metadata(self, code: str | int) -> dict[str, Any]:
        item = self.get(code) or {}
        return {"dictionary_version": self.payload.get("version", "unknown"),
                "review_status": item.get("review_status", "UNKNOWN"),
                "evidence_status": item.get("evidence_status", "UNKNOWN"),
                "theme_search_terms": self.terms(code)}
