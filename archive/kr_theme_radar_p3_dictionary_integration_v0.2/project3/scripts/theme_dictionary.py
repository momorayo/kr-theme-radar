from __future__ import annotations
import json
from pathlib import Path
from typing import Any

DEFAULT_MAX_THEME_QUERIES = 1

class ThemeDictionary:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.payload: dict[str, Any] = {}
        self.by_code: dict[str, dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.payload, self.by_code = {}, {}
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            themes = payload.get("themes", []) if isinstance(payload, dict) else []
            self.payload = payload if isinstance(payload, dict) else {}
            self.by_code = {str(x.get("theme_code")): x for x in themes if isinstance(x, dict)}
        except (OSError, ValueError, TypeError):
            self.payload, self.by_code = {}, {}

    def get(self, theme_code: str) -> dict[str, Any] | None:
        return self.by_code.get(str(theme_code))

    def terms(self, theme_code: str) -> list[str]:
        item = self.get(theme_code) or {}
        raw = item.get("theme_search_terms", [])
        return list(dict.fromkeys(str(x).strip() for x in raw if str(x).strip())) if isinstance(raw, list) else []

    def theme_query(self, theme_code: str, fallback_name: str) -> str:
        terms = self.terms(theme_code)
        return terms[0] if terms else str(fallback_name).strip()

    def company_query(self, theme_code: str, company_name: str) -> str:
        terms = self.terms(theme_code)
        if not terms:
            return str(company_name).strip()
        # Keep the query compact and API-efficient. Relevance is verified after retrieval.
        return f"{company_name} {terms[0]}"

    def company_fallback_query(self, company_name: str) -> str:
        return str(company_name).strip()
