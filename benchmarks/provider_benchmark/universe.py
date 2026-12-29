from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9), name="KST")
SCHEMA_VERSION = 1
MAX_SYMBOLS = 200
SUPPORTED_SCOPES = (10, 30, 50, 100)
_SYMBOL = re.compile(r"^(?:\d{1,6}|[0-9A-Z]{6})$")


def normalize_symbol(value: Any) -> str:
    raw = str(value or "").strip().upper()
    if not _SYMBOL.fullmatch(raw):
        raise ValueError(f"종목코드는 1~6자리 숫자 또는 6자리 영문자 포함 코드여야 합니다: {raw!r}")
    return raw.zfill(6) if raw.isdigit() else raw


def symbol_hash(symbols: list[str] | tuple[str, ...]) -> str:
    return hashlib.sha256("\n".join(symbols).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Universe:
    universe_id: str
    created_at: str
    symbols: tuple[str, ...]
    symbols_sha256: str
    source: str | None = None

    @classmethod
    def from_symbols(
        cls,
        symbols: list[str] | tuple[str, ...],
        *,
        universe_id: str = "",
        created_at: str | None = None,
        source: str | None = None,
    ) -> "Universe":
        normalized: list[str] = []
        seen: set[str] = set()
        for value in symbols:
            code = normalize_symbol(value)
            if code in seen:
                raise ValueError(f"종목 목록에 중복 코드가 있습니다: {code}")
            seen.add(code)
            normalized.append(code)
        if not normalized:
            raise ValueError("종목 목록이 비어 있습니다.")
        if len(normalized) > MAX_SYMBOLS:
            raise ValueError(f"종목 수가 {MAX_SYMBOLS}개를 초과합니다.")
        stamp = created_at or datetime.now(KST).isoformat(timespec="seconds")
        return cls(
            universe_id=universe_id or f"universe-{symbol_hash(normalized)[:12]}",
            created_at=stamp,
            symbols=tuple(normalized),
            symbols_sha256=symbol_hash(normalized),
            source=source,
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Universe":
        if payload.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"지원하지 않는 universe schema_version: {payload.get('schema_version')}")
        symbols = payload.get("symbols")
        if not isinstance(symbols, list):
            raise ValueError("symbols는 JSON 배열이어야 합니다.")
        universe = cls.from_symbols(
            symbols,
            universe_id=str(payload.get("universe_id") or ""),
            created_at=str(payload.get("created_at") or ""),
            source=str(payload.get("source")) if payload.get("source") else None,
        )
        if payload.get("symbol_count") not in (None, len(universe.symbols)):
            raise ValueError("symbol_count가 symbols 길이와 일치하지 않습니다.")
        declared_hash = payload.get("symbols_sha256")
        if declared_hash and declared_hash != universe.symbols_sha256:
            raise ValueError("symbols_sha256 검증에 실패했습니다.")
        return universe

    @classmethod
    def from_csv(cls, path: str | Path, *, universe_id: str = "") -> "Universe":
        source = Path(path).expanduser()
        if not source.is_file():
            raise FileNotFoundError(f"입력 CSV를 찾을 수 없습니다: {source}")
        with source.open("r", newline="", encoding="utf-8-sig") as fp:
            reader = csv.DictReader(fp)
            fields = set(reader.fieldnames or [])
            field = next((name for name in ("stk_cd", "symbol", "code") if name in fields), None)
            if not field:
                raise ValueError("CSV에 stk_cd, symbol 또는 code 열이 필요합니다.")
            symbols = [row.get(field, "") for row in reader]
        return cls.from_symbols(
            symbols,
            universe_id=universe_id,
            source=source.name,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "universe_id": self.universe_id,
            "created_at": self.created_at,
            "symbol_count": len(self.symbols),
            "symbols_sha256": self.symbols_sha256,
            "symbols": list(self.symbols),
        }
        if self.source:
            payload["source"] = self.source
        return payload

    def select(self, count: int) -> tuple[str, ...]:
        if count not in SUPPORTED_SCOPES:
            raise ValueError(f"지원 범위는 {SUPPORTED_SCOPES}입니다.")
        if count > len(self.symbols):
            raise ValueError(f"T{count}에 {count}개가 필요하지만 입력 목록은 {len(self.symbols)}개입니다.")
        return self.symbols[:count]


def load_universe(path: str | Path) -> Universe:
    source = Path(path).expanduser()
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Universe JSON 최상위는 객체여야 합니다.")
    return Universe.from_dict(payload)


def write_universe(universe: Universe, path: str | Path) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(json.dumps(universe.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, target)
    return target
