from __future__ import annotations

from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any

KST = timezone(timedelta(hours=9), name="KST")


def as_kst_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=KST)
    return value.astimezone(KST).isoformat(timespec="milliseconds")


def parse_source_timestamp(value: Any, received_at: datetime, *, kind: str = "generic") -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=KST)
        return parsed

    raw = str(value).strip()
    if not raw:
        return None

    # Kiwoom 0B field 20 is HHMMSS. It may arrive as a string or an integer;
    # handle it before generic numeric epoch parsing.
    if kind == "kiwoom" and raw.isdigit() and len(raw) <= 6:
        try:
            clock = raw.zfill(6)
            local_date = received_at.astimezone(KST).date()
            return datetime.strptime(
                local_date.strftime("%Y%m%d") + clock, "%Y%m%d%H%M%S"
            ).replace(tzinfo=KST)
        except ValueError:
            return None

    if raw.isdigit() and len(raw) == 14:
        try:
            return datetime.strptime(raw, "%Y%m%d%H%M%S").replace(tzinfo=KST)
        except ValueError:
            return None

    if raw.isdigit() and len(raw) in (10, 13):
        number = float(raw) / (1000 if len(raw) == 13 else 1)
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None

    try:
        numeric = float(raw)
        if numeric > 10_000_000_000:
            numeric /= 1000
        if numeric >= 100_000_000:
            return datetime.fromtimestamp(numeric, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        pass

    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return parsed


def normalize_price(value: Any) -> str | None:
    if value in (None, ""):
        return None
    raw = str(value).strip().replace(",", "")
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number == 0:
        return None
    # Kiwoom encodes direction in the sign of field 10; price is its magnitude.
    number = abs(number)
    return format(number.normalize(), "f")


class RunRecorder:
    """Provider-neutral observation recorder; provider-specific labels are added by adapters."""

    def __init__(self, provider: str, symbols: tuple[str, ...] | list[str], started_at: datetime):
        self.provider = provider
        self.symbols = tuple(symbols)
        self.started_at = started_at
        self.rows = {
            code: {
                "symbol": code,
                "status": "no_observation",
                "observation_count": 0,
                "price_change_count": 0,
                "observation_change_count": 0,
                "first_received_at": None,
                "first_observation_ms": None,
                "first_after_registration_ms": None,
                "first_request_rtt_ms": None,
                "last_received_at": None,
                "original_received_at": None,
                "replay_at": None,
                "source_timestamp": None,
                "first_source_timestamp_raw": None,
                "last_source_timestamp_raw": None,
                "source_receive_delta_ms_first": None,
                "source_receive_delta_ms_last": None,
                "source_receive_delta_ms_min": None,
                "source_receive_delta_ms_max": None,
                "source_receive_delta_ms_avg": None,
                "source_receive_delta_sample_count": 0,
                "last_price": None,
                "first_data_age_ms": None,
                "last_data_age_ms": None,
                "data_age_ms_avg": None,
                "data_age_ms_max": None,
                "timestamp_future_count": 0,
            }
            for code in self.symbols
        }
        self._ages: dict[str, list[float]] = {code: [] for code in self.symbols}
        self._source_receive_deltas: dict[str, list[float]] = {
            code: [] for code in self.symbols
        }
        self._last_values: dict[str, tuple[str, str | None] | None] = {code: None for code in self.symbols}
        self.first_valid_observation_ms: float | None = None
        self.all_symbols_first_observation_ms: float | None = None
        self.observation_count = 0
        self.price_change_count = 0
        self.observation_change_count = 0
        self.timestamp_future_count = 0

    def record(
        self,
        symbol: str,
        price: Any,
        source_timestamp: Any,
        *,
        received_at: datetime,
        elapsed_ms: float,
        after_registration_ms: float | None = None,
        request_rtt_ms: float | None = None,
        timestamp_kind: str = "generic",
    ) -> bool:
        if symbol not in self.rows:
            return False
        normalized = normalize_price(price)
        if normalized is None:
            return False

        source_dt = parse_source_timestamp(source_timestamp, received_at, kind=timestamp_kind)
        source_iso = as_kst_iso(source_dt) if source_dt else None
        row = self.rows[symbol]
        first_observation = row["observation_count"] == 0
        previous = self._last_values[symbol]
        row["observation_count"] += 1
        row["status"] = "observed"
        row["last_received_at"] = as_kst_iso(received_at)
        row["source_timestamp"] = source_iso
        raw_source_timestamp = (
            source_timestamp if isinstance(source_timestamp, (str, int, float, bool))
            else str(source_timestamp) if source_timestamp is not None else None
        )
        if first_observation:
            row["first_source_timestamp_raw"] = raw_source_timestamp
        row["last_source_timestamp_raw"] = raw_source_timestamp
        row["last_price"] = normalized
        row["last_data_age_ms"] = None
        self.observation_count += 1

        if previous is not None:
            if previous[0] != normalized:
                row["price_change_count"] += 1
                self.price_change_count += 1
            if previous != (normalized, source_iso):
                row["observation_change_count"] += 1
                self.observation_change_count += 1
        self._last_values[symbol] = (normalized, source_iso)

        if row["first_received_at"] is None:
            row["first_received_at"] = as_kst_iso(received_at)
            row["first_observation_ms"] = round(max(0.0, elapsed_ms), 3)
            row["first_after_registration_ms"] = (
                round(max(0.0, after_registration_ms), 3)
                if after_registration_ms is not None else None
            )
            row["first_request_rtt_ms"] = request_rtt_ms
            if (self.first_valid_observation_ms is None
                    or elapsed_ms < self.first_valid_observation_ms):
                self.first_valid_observation_ms = round(max(0.0, elapsed_ms), 3)

        if source_dt is not None:
            age_ms = (received_at - source_dt).total_seconds() * 1000
            self._source_receive_deltas[symbol].append(age_ms)
            deltas = self._source_receive_deltas[symbol]
            row["source_receive_delta_ms_first"] = (
                round(age_ms, 3)
                if row["source_receive_delta_sample_count"] == 0
                else row["source_receive_delta_ms_first"]
            )
            row["source_receive_delta_ms_last"] = round(age_ms, 3)
            row["source_receive_delta_ms_min"] = round(min(deltas), 3)
            row["source_receive_delta_ms_max"] = round(max(deltas), 3)
            row["source_receive_delta_sample_count"] += 1
            if age_ms < 0:
                row["timestamp_future_count"] += 1
                self.timestamp_future_count += 1
            else:
                self._ages[symbol].append(age_ms)
                row["last_data_age_ms"] = age_ms
                if first_observation:
                    row["first_data_age_ms"] = age_ms

        if self.all_symbols_first_observation_ms is None and all(
            item["observation_count"] > 0 for item in self.rows.values()
        ):
            self.all_symbols_first_observation_ms = round(max(
                float(item["first_observation_ms"] or 0) for item in self.rows.values()
            ), 3)
        return True

    def symbol_rows(self) -> list[dict[str, Any]]:
        output = []
        for code in self.symbols:
            row = dict(self.rows[code])
            ages = self._ages[code]
            deltas = self._source_receive_deltas[code]
            row["data_age_ms_avg"] = round(sum(ages) / len(ages), 3) if ages else None
            row["data_age_ms_max"] = round(max(ages), 3) if ages else None
            row["source_receive_delta_ms_avg"] = (
                round(sum(deltas) / len(deltas), 3) if deltas else None
            )
            output.append(row)
        return output

    def summary(self, elapsed_ms: float) -> dict[str, Any]:
        rows = self.symbol_rows()
        observed = sum(1 for row in rows if row["observation_count"] > 0)
        ages = [age for values in self._ages.values() for age in values]
        source_receive_deltas = [
            delta for values in self._source_receive_deltas.values() for delta in values
        ]
        return {
            "provider": self.provider,
            "started_at": as_kst_iso(self.started_at),
            "first_valid_observation_ms": self.first_valid_observation_ms,
            "all_symbols_first_observation_ms": self.all_symbols_first_observation_ms,
            "collection_elapsed_ms": round(max(0.0, elapsed_ms), 3),
            "requested_symbol_count": len(self.symbols),
            "observed_symbol_count": observed,
            "missing_observation_symbol_count": len(self.symbols) - observed,
            "observation_count": self.observation_count,
            "price_change_count": self.price_change_count,
            "observation_change_count": self.observation_change_count,
            "data_age_ms_avg": round(sum(ages) / len(ages), 3) if ages else None,
            "data_age_ms_median": round(median(ages), 3) if ages else None,
            "data_age_ms_max": round(max(ages), 3) if ages else None,
            "timestamp_future_count": self.timestamp_future_count,
            "source_timestamp_date_basis": (
                "local_receive_date_for_HHMMSS"
                if self.provider == "kiwoom_ws_0b" else None
            ),
            "source_receive_delta_sample_count": len(source_receive_deltas),
            "source_receive_delta_ms_avg": (
                round(sum(source_receive_deltas) / len(source_receive_deltas), 3)
                if source_receive_deltas else None
            ),
            "source_receive_delta_ms_min": (
                round(min(source_receive_deltas), 3) if source_receive_deltas else None
            ),
            "source_receive_delta_ms_max": (
                round(max(source_receive_deltas), 3) if source_receive_deltas else None
            ),
            "symbols": rows,
        }
