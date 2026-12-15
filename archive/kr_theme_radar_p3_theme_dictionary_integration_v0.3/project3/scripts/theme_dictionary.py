from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parents[2]
DEFAULT_PATH = BASE / "data" / "project3" / "theme_keyword_dictionary.json"


class ThemeDictionary:
    """Read-only loader for the reviewed candidate theme keyword dictionary."""

    def __init__(self, path: str | Path = DEFAULT_PATH):
        self.path = Path(path)
        self.payload: dict[str, Any] = {}
        self.themes: dict[str, dict[str, Any]] = {}
        self.load_error: str | None = None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            rows = payload.get("themes", [])
            if not isinstance(rows, list):
                raise ValueError("themes 필드가 배열이 아닙니다.")
            indexed = {}
            for row in rows:
                if not isinstance(row, dict) or row.get("theme_code") is None:
                    continue
                indexed[str(row["theme_code"]).strip()] = row
            self.payload, self.themes = payload, indexed
        except (OSError, ValueError, TypeError) as exc:
            self.load_error = f"{type(exc).__name__}: {exc}"

    @property
    def available(self) -> bool:
        return bool(self.themes)

    @property
    def operational_status(self) -> str:
        return str(self.payload.get("operational_status", "UNAVAILABLE"))

    def get(self, theme_code: str | int) -> dict[str, Any] | None:
        return self.themes.get(str(theme_code).strip())

    def theme_terms(self, theme_code: str | int, limit: int = 3) -> list[str]:
        row = self.get(theme_code) or {}
        terms = row.get("theme_search_terms", [])
        if not isinstance(terms, list):
            return []
        out, seen = [], set()
        for term in terms:
            value = " ".join(str(term).split()).strip()
            key = value.casefold()
            if value and key not in seen:
                seen.add(key)
                out.append(value)
            if len(out) >= max(1, min(int(limit), 10)):
                break
        return out

    def status(self) -> dict[str, Any]:
        summary = self.payload.get("validation_summary", {})
        return {
            "available": self.available,
            "theme_count": len(self.themes),
            "version": self.payload.get("version"),
            "operational_status": self.operational_status,
            "naver_api_validation": summary.get("naver_api_validation", "UNKNOWN"),
            "company_business_relevance": summary.get("company_business_relevance", "UNKNOWN"),
            "load_error": self.load_error,
        }


THEME_DICTIONARY = ThemeDictionary()
