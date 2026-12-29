from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import json
import os
import socket
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from provider_benchmark.cache import QuoteCache
from provider_benchmark.cli import main as cli_main
from provider_benchmark.metrics import KST, RunRecorder, parse_source_timestamp
from provider_benchmark.providers import KiwoomWebSocketProvider, TossRestProvider
from provider_benchmark.runner import run_suite, write_results
from provider_benchmark.session import validate_session_label
from provider_benchmark.universe import Universe, load_universe, write_universe

ROOT = Path(__file__).resolve().parents[2]
INTRADAY = datetime(2026, 12, 16, 10, 0, tzinfo=KST)
AFTER_HOURS = datetime(2026, 12, 16, 16, 0, tzinfo=KST)
_NETWORK_BLOCKERS = []


def _guard_socket_call(original):
    def guarded(*args, **kwargs):
        address = args[-1] if args else None
        host = address[0] if isinstance(address, tuple) and address else address
        if host in {"127.0.0.1", "::1", "localhost"}:
            return original(*args, **kwargs)
        raise AssertionError("provider_benchmark tests must not open external network connections")
    return guarded


def setUpModule():
    for target in ("socket.socket.connect", "socket.socket.connect_ex", "socket.create_connection"):
        original = getattr(socket.socket, "connect", None) if target.endswith(".connect") else None
        if target.endswith(".connect_ex"):
            original = getattr(socket.socket, "connect_ex")
        elif target == "socket.create_connection":
            original = socket.create_connection
        blocker = patch(target, new=_guard_socket_call(original))
        blocker.start()
        _NETWORK_BLOCKERS.append(blocker)


def tearDownModule():
    for blocker in reversed(_NETWORK_BLOCKERS):
        blocker.stop()


class FakeClock:
    def __init__(self, start: float = 0.0):
        self.value = start

    def __call__(self):
        return self.value

    def advance(self, seconds: float):
        self.value += seconds


class FakeTossClient:
    def __init__(self, payload=None, *, statuses=(200,), error=None):
        self.payload = {"prices": []} if payload is None else payload
        self.statuses = statuses
        self.error = error
        self.request_metrics = []
        self.token_metrics = []
        self.requested_symbols = []

    def prices(self, symbols):
        self.requested_symbols.append(list(symbols))
        self.token_metrics.append({"source": "instance_cache", "total_seconds": 0.001})
        self.request_metrics.append({
            "client_total_seconds": 0.004,
            "http_elapsed_seconds": 0.002,
            "rate_limiter_wait_seconds": 0.001,
            "request_attempt_count": len(self.statuses),
            "retry_count": sum(status == 429 for status in self.statuses[:-1]),
            "final_http_status": self.statuses[-1] if self.statuses else None,
            "attempt_details": [
                {
                    "status_code": status, "http_seconds": 0.002,
                    "token_call_seconds": 0.0005,
                    "limiter_reported_wait_seconds": 0.001 if index == 0 else 0.003,
                    "retry_after_seconds": 0.05 if status == 429 else None,
                }
                for index, status in enumerate(self.statuses)
            ],
            "retries": [
                {"wait_seconds": 0.05, "actual_wait_seconds": 0.03}
                for status in self.statuses[:-1] if status == 429
            ],
        })
        if self.error:
            raise self.error
        return self.payload


class SequenceTossClient(FakeTossClient):
    def __init__(self, payloads):
        super().__init__()
        self.payloads = list(payloads)

    def prices(self, symbols):
        self.requested_symbols.append(list(symbols))
        self.token_metrics.append({"source": "instance_cache", "total_seconds": 0.001})
        self.request_metrics.append({
            "client_total_seconds": 0.001,
            "http_elapsed_seconds": 0.001,
            "rate_limiter_wait_seconds": 0,
            "request_attempt_count": 1,
            "final_http_status": 200,
            "attempt_details": [{
                "status_code": 200, "http_seconds": 0.001,
                "limiter_reported_wait_seconds": 0,
            }],
            "retries": [],
        })
        return self.payloads.pop(0) if self.payloads else {"prices": []}


class FakeWebSocket:
    def __init__(self, messages=(), *, clock=None, idle_step=0.01, close_error=None):
        self.messages = list(messages)
        self.clock = clock
        self.idle_step = idle_step
        self.close_error = close_error
        self.sent = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        if self.messages:
            action = self.messages.pop(0)
            if action is None:
                if self.clock:
                    self.clock.advance(2.1)
                raise asyncio.TimeoutError()
            if isinstance(action, dict) and "message" in action:
                if self.clock:
                    self.clock.advance(action.get("advance", 0))
                action = action["message"]
            return json.dumps(action)
        if self.close_error:
            error, self.close_error = self.close_error, None
            raise error
        if self.clock:
            self.clock.advance(self.idle_step)
        raise asyncio.TimeoutError()


class FakeConnector:
    def __init__(self, sockets):
        self.sockets = list(sockets)
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        if not self.sockets:
            raise OSError("fake connection unavailable")
        return self.sockets.pop(0)


def login_and_register(*, real_data=None):
    messages = [
        {"trnm": "LOGIN", "return_code": "0"},
        {"trnm": "REG", "return_code": "0"},
    ]
    if real_data is not None:
        messages.append({"trnm": "REAL", "data": real_data})
    return messages


def fixed_wall_clock(clock):
    base = datetime(2026, 12, 16, 10, 0, tzinfo=KST)
    return lambda: base + timedelta(seconds=clock())


def kiwoom_provider(sockets, *, max_reconnects=0, clock=None, **kwargs):
    clock = clock or FakeClock()
    for socket in sockets:
        if isinstance(socket, FakeWebSocket) and socket.clock is None:
            socket.clock = clock
    connector = FakeConnector(sockets)
    provider = KiwoomWebSocketProvider(
        lambda: "synthetic-token", connector, max_reconnects=max_reconnects,
        clock=clock, wall_clock=fixed_wall_clock(clock),
        sleeper=lambda seconds: _fake_sleep(clock, seconds), **kwargs,
    )
    return provider, connector, clock


async def _fake_sleep(clock, seconds):
    clock.advance(seconds)


class UniverseTests(unittest.TestCase):
    def test_universe_preserves_order_normalizes_and_hashes(self):
        universe = Universe.from_symbols(["5930", "000660"], universe_id="fixed")
        self.assertEqual(universe.symbols, ("005930", "000660"))
        self.assertEqual(len(universe.symbols_sha256), 64)

    def test_universe_file_validates_declared_hash_and_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "universe.json"
            universe = Universe.from_symbols([f"{n:06d}" for n in range(100)])
            write_universe(universe, path)
            loaded = load_universe(path)
            self.assertEqual(loaded.symbols, universe.symbols)
            self.assertEqual(len(loaded.select(100)), 100)
            bad = loaded.to_dict()
            bad["symbols_sha256"] = "wrong"
            with self.assertRaisesRegex(ValueError, "sha256"):
                Universe.from_dict(bad)

    def test_duplicate_or_invalid_codes_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "중복"):
            Universe.from_symbols(["005930", "5930"])
        with self.assertRaises(ValueError):
            Universe.from_symbols(["ABC"])


class TossProviderTests(unittest.TestCase):
    def test_normal_response_measures_first_and_complete_collection(self):
        timestamp = datetime.now(KST).isoformat()
        client = FakeTossClient({"prices": [
            {"symbol": "005930", "lastPrice": "70000", "timestamp": timestamp},
            {"symbol": "000660", "lastPrice": "100000", "timestamp": timestamp},
        ]})
        result = asyncio.run(TossRestProvider(client).collect(
            ("005930", "000660"), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(result["snapshot_count"], 2)
        self.assertEqual(result["snapshot_coverage_pct"], 100)
        self.assertEqual(result["request_rtt_ms_avg"], 2)
        self.assertEqual(result["rate_limiter_wait_ms"], 1)
        self.assertEqual(result["request_attempt_count"], 1)
        self.assertEqual(result["retry_count"], 0)
        self.assertEqual(result["retry_wait_ms"], 0)
        self.assertEqual(result["final_http_status"], 200)
        self.assertIsNotNone(result["first_snapshot_ms"])
        self.assertEqual(result["all_snapshots_first_received_ms"], result["complete_collection_ms"])
        self.assertIsNotNone(result["symbols"][0]["first_received_at"])

    def test_partial_response_reports_missing_symbol_not_api_error(self):
        client = FakeTossClient({"prices": [{"symbol": "005930", "lastPrice": 70000}]})
        result = asyncio.run(TossRestProvider(client).collect(
            ("005930", "000660"), scope="T10", session_type="after_hours",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(result["snapshot_count"], 1)
        self.assertEqual(result["missing_snapshot_count"], 1)
        self.assertEqual(result["api_error_count"], 0)
        self.assertIsNone(result["complete_collection_ms"])

    def test_empty_and_malformed_responses_are_separate(self):
        empty = asyncio.run(TossRestProvider(FakeTossClient({"prices": []})).collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        malformed = asyncio.run(TossRestProvider(FakeTossClient({"unexpected": "shape"})).collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(empty["empty_response_count"], 1)
        self.assertEqual(empty["api_error_count"], 0)
        self.assertEqual(malformed["malformed_response_count"], 1)
        self.assertEqual(malformed["api_error_count"], 1)
        malformed_row = asyncio.run(TossRestProvider(FakeTossClient({"prices": [{}]})).collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(malformed_row["malformed_quote_row_count"], 1)
        self.assertEqual(malformed_row["symbols"][0]["no_data_reason"], "malformed_quote_row")

    def test_api_error_and_429_attempts_are_counted_separately(self):
        client = FakeTossClient(statuses=(429, 500), error=RuntimeError("private-response-value"))
        result = asyncio.run(TossRestProvider(client).collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(result["api_error_count"], 1)
        self.assertEqual(result["failed_request_count"], 1)
        self.assertEqual(result["rate_limit_count"], 1)
        self.assertNotIn("private-response-value", json.dumps(result))

    def test_success_after_429_records_rate_limit_and_api_time(self):
        client = FakeTossClient(
            {"prices": [{"symbol": "005930", "lastPrice": 70000}]},
            statuses=(429, 200),
        )
        result = asyncio.run(TossRestProvider(client).collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(result["snapshot_count"], 1)
        self.assertEqual(result["rate_limit_count"], 1)
        self.assertEqual(result["request_rtt_sample_count"], 2)
        self.assertEqual(result["request_attempt_count"], 2)
        self.assertEqual(result["retry_count"], 1)
        self.assertEqual(result["retry_wait_ms"], 30)
        self.assertEqual(result["cooldown_scheduled_ms"], 50)
        self.assertIsNone(result["cooldown_wait_ms"])

    def test_repeated_price_change_counts_a_realtime_update(self):
        timestamp = datetime.now(KST).isoformat()
        client = SequenceTossClient([
            {"prices": [{"symbol": "005930", "lastPrice": "70000", "timestamp": timestamp}]},
            {"prices": [{"symbol": "005930", "lastPrice": "70100", "timestamp": timestamp}]},
        ])
        result = asyncio.run(TossRestProvider(client).collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.1, poll_interval_seconds=0.001,
        ))
        row = result["symbols"][0]
        self.assertGreaterEqual(row["observation_count"], 2)
        self.assertEqual(row["price_change_count"], 1)
        self.assertEqual(row["last_price"], "70100")

    def test_oauth_lookup_time_is_limited_to_current_run(self):
        client = FakeTossClient({"prices": [{"symbol": "005930", "lastPrice": 70000}]})
        provider = TossRestProvider(client)
        first = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        second = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(first["oauth_token_lookup_ms"], 1)
        self.assertEqual(second["oauth_token_lookup_ms"], 1)

    def test_toss_provider_passes_exact_input_order(self):
        symbols = ("005930", "000660", "035420")
        client = FakeTossClient({"prices": []})
        asyncio.run(TossRestProvider(client).collect(
            symbols, scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=0.1,
        ))
        self.assertEqual(client.requested_symbols, [list(symbols)])


class KiwoomProviderTests(unittest.TestCase):
    def test_registration_success_and_first_trade_are_separate(self):
        now = "100000"
        socket = FakeWebSocket(login_and_register(real_data=[
            {"type": "0B", "item": "005930", "values": {"10": "+70000", "20": now}},
            {"type": "0B", "item": "000660", "values": {"10": "+100000", "20": now}},
        ]))
        provider, _, _ = kiwoom_provider([socket])
        result = asyncio.run(provider.collect(
            ("005930", "000660"), scope="T10", session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1,
        ))
        self.assertTrue(result["login_success"])
        self.assertTrue(result["registration_accepted"])
        self.assertEqual(result["registration_group_requested_count"], 1)
        self.assertEqual(result["registration_group_accepted_count"], 1)
        self.assertEqual(result["registration_requested_symbol_count"], 2)
        self.assertIsNone(result["registration_accepted_symbol_count"])
        self.assertEqual(result["registration_acceptance_granularity"], "group_ack")
        self.assertEqual(result["trade_event_received_symbol_count"], 2)
        self.assertEqual(result["trade_event_symbol_count"], 2)
        self.assertEqual(result["valid_trade_price_symbol_count"], 2)
        self.assertEqual(result["valid_trade_price_event_count"], 2)
        self.assertEqual(result["no_trade_event_symbol_count"], 0)
        self.assertEqual(result["trade_event_count"], 2)
        self.assertTrue(all(
            row["registration_symbol_acceptance_status"] == "individual_ack_unavailable"
            for row in result["symbols"]
        ))
        self.assertIsNotNone(result["registration_request_to_ack_ms"])
        self.assertIsNotNone(result["first_trade_event_ms"])
        self.assertIsNone(result["request_rtt_ms"])

    def test_registration_accepted_but_no_trade_is_not_a_connection_drop(self):
        provider, _, _ = kiwoom_provider([FakeWebSocket(login_and_register())])
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="after_hours",
            duration_seconds=0.04, poll_interval_seconds=1,
        ))
        self.assertTrue(result["registration_accepted"])
        self.assertEqual(result["trade_event_symbol_count"], 0)
        self.assertEqual(result["connection_drop_count"], 0)
        self.assertEqual(result["symbols"][0]["no_data_reason"], "no_trade_event_in_window")

    def test_trade_event_with_invalid_price_counts_event_but_not_valid_snapshot(self):
        socket = FakeWebSocket(login_and_register(real_data=[
            {"type": "0B", "item": "005930", "values": {"10": "not-a-price", "20": "100000"}},
        ]))
        provider, _, _ = kiwoom_provider([socket])
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1,
        ))
        self.assertEqual(result["trade_event_count"], 1)
        self.assertEqual(result["trade_event_symbol_count"], 1)
        self.assertEqual(result["trade_event_received_symbol_count"], 1)
        self.assertEqual(result["valid_trade_price_symbol_count"], 0)
        self.assertEqual(result["valid_trade_price_event_count"], 0)
        self.assertEqual(result["invalid_trade_price_event_count"], 1)
        self.assertEqual(result["symbols"][0]["no_data_reason"], "trade_event_without_valid_price")

    def test_trade_event_missing_price_field_is_still_counted_as_invalid(self):
        socket = FakeWebSocket(login_and_register(real_data=[
            {"type": "0B", "item": "005930", "values": {"20": "100000"}},
        ]))
        provider, _, _ = kiwoom_provider([socket])
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1,
        ))
        self.assertEqual(result["trade_event_count"], 1)
        self.assertEqual(result["trade_event_symbol_count"], 1)
        self.assertEqual(result["trade_event_received_symbol_count"], 1)
        self.assertEqual(result["valid_trade_price_symbol_count"], 0)
        self.assertEqual(result["valid_trade_price_event_count"], 0)
        self.assertEqual(result["invalid_trade_price_event_count"], 1)

    def test_trade_event_with_malformed_values_is_still_counted_as_invalid(self):
        socket = FakeWebSocket(login_and_register(real_data=[
            {"type": "0B", "item": "005930", "values": "malformed"},
        ]))
        provider, _, _ = kiwoom_provider([socket])
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1,
        ))
        self.assertEqual(result["trade_event_count"], 1)
        self.assertEqual(result["trade_event_symbol_count"], 1)
        self.assertEqual(result["trade_event_received_symbol_count"], 1)
        self.assertEqual(result["valid_trade_price_symbol_count"], 0)
        self.assertEqual(result["valid_trade_price_event_count"], 0)
        self.assertEqual(result["invalid_trade_price_event_count"], 1)

    def test_duplicate_events_do_not_inflate_unique_symbol_counts(self):
        socket = FakeWebSocket(login_and_register(real_data=[
            {"type": "0B", "item": "005930", "values": {"10": "+70000", "20": "100000"}},
            {"type": "0B", "item": "005930", "values": {"10": "+70100", "20": "100001"}},
            {"type": "0B", "item": "000660", "values": {"10": "+100000", "20": "100002"}},
        ]))
        provider, _, _ = kiwoom_provider([socket])
        result = asyncio.run(provider.collect(
            ("005930", "000660", "035420"), scope="T10", session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1,
        ))
        self.assertEqual(result["registration_group_accepted_count"], 1)
        self.assertIsNone(result["registration_accepted_symbol_count"])
        self.assertEqual(result["trade_event_count"], 3)
        self.assertEqual(result["trade_event_received_symbol_count"], 2)
        self.assertEqual(result["valid_trade_price_event_count"], 3)
        self.assertEqual(result["valid_trade_price_symbol_count"], 2)
        self.assertEqual(result["no_trade_event_symbol_count"], 1)
        first = next(row for row in result["symbols"] if row["symbol"] == "005930")
        self.assertEqual(first["trade_event_count"], 2)
        self.assertEqual(first["valid_trade_price_event_count"], 2)

    def test_malformed_real_frame_is_distinct_from_normal_no_trade(self):
        socket = FakeWebSocket(login_and_register(real_data="damaged-frame"))
        provider, _, _ = kiwoom_provider([socket])
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1,
        ))
        self.assertEqual(result["malformed_real_frame_count"], 1)
        self.assertEqual(result["no_trade_event_symbol_count"], 1)
        self.assertEqual(result["symbols"][0]["no_data_reason"], "malformed_real_frame_observed")

    def test_result_json_and_csv_preserve_kiwoom_metric_granularity(self):
        universe = Universe.from_symbols(["005930", "000660", *[f"{n:06d}" for n in range(1, 9)]])
        socket = FakeWebSocket(login_and_register(real_data=[
            {"type": "0B", "item": "005930", "values": {"10": "+70000", "20": "100000"}},
        ]))
        kiwoom, _, _ = kiwoom_provider([socket])
        payload = asyncio.run(run_suite(
            universe, [kiwoom], scopes=(10,), session_type="intraday",
            duration_seconds=0.02, poll_interval_seconds=1, rounds=1,
            session_now=INTRADAY,
        ))
        with tempfile.TemporaryDirectory() as temp:
            paths = write_results(payload, temp)
            saved = json.loads(paths["json"].read_text(encoding="utf-8"))
            result = saved["results"][0]
            self.assertEqual(result["registration_group_accepted_count"], 1)
            self.assertIsNone(result["registration_accepted_symbol_count"])
            self.assertEqual(result["source_timestamp_date_basis"], "local_receive_date_for_HHMMSS")
            self.assertEqual(result["source_receive_delta_sample_count"], 1)
            with paths["summary_csv"].open(encoding="utf-8-sig", newline="") as fp:
                reader = csv.DictReader(fp)
                fields = reader.fieldnames
                summary_row = next(reader)
            self.assertEqual(len(fields), len(set(fields)))
            self.assertEqual(summary_row["registration_group_accepted_count"], "1")
            self.assertEqual(summary_row["registration_accepted_symbol_count"], "")
            self.assertEqual(summary_row["valid_trade_price_symbol_count"], "1")
            self.assertEqual(summary_row["source_receive_delta_sample_count"], "1")
            with paths["symbols_csv"].open(encoding="utf-8-sig", newline="") as fp:
                detail_rows = list(csv.DictReader(fp))
            self.assertEqual(detail_rows[0]["registration_symbol_acceptance_status"], "individual_ack_unavailable")
            self.assertEqual(detail_rows[0]["first_source_timestamp_raw"], "100000")
            self.assertEqual(detail_rows[0]["last_source_timestamp_raw"], "100000")
            self.assertEqual(float(detail_rows[0]["source_receive_delta_ms_first"]), 0.0)

    def test_login_ack_after_multiple_short_receive_timeouts_is_accepted(self):
        clock = FakeClock()
        socket = FakeWebSocket([
            None,
            {"advance": 0.2, "message": {"trnm": "LOGIN", "return_code": "0"}},
            None,
            {"advance": 0.2, "message": {"trnm": "REG", "return_code": "0"}},
        ], clock=clock)
        provider, _, _ = kiwoom_provider(
            [socket], clock=clock, handshake_timeout_seconds=5,
        )
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=1,
        ))
        self.assertTrue(result["login_success"])
        self.assertTrue(result["registration_accepted"])
        self.assertEqual(result["registration_failure_count"], 0)
        self.assertGreaterEqual(result["time_to_registration_ms"], 4400)

    def test_registration_ack_can_arrive_after_two_seconds(self):
        clock = FakeClock()
        socket = FakeWebSocket([
            {"advance": 2.2, "message": {"trnm": "LOGIN", "return_code": "0"}},
            {"advance": 2.3, "message": {"trnm": "REG", "return_code": "0"}},
        ], clock=clock)
        provider, _, _ = kiwoom_provider([socket], clock=clock)
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=1,
        ))
        self.assertTrue(result["registration_accepted"])
        self.assertEqual(result["registration_failure_count"], 0)
        self.assertEqual(result["time_to_registration_ms"], 4500)

    def test_handshake_no_response_reaches_absolute_deadline(self):
        clock = FakeClock()
        provider, connector, _ = kiwoom_provider(
            [FakeWebSocket([], clock=clock)], clock=clock,
            handshake_timeout_seconds=5, max_reconnects=0,
        )
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=1, poll_interval_seconds=1,
        ))
        self.assertEqual(connector.calls, 1)
        self.assertEqual(result["terminal_failure_category"], "handshake_timeout")
        self.assertGreaterEqual(result["collection_elapsed_ms"], 5000)
        self.assertEqual(result["registration_failure_count"], 0)
        self.assertEqual(result["login_failure_count"], 1)

    def test_ping_is_echoed_and_ping_only_connection_times_out(self):
        clock = FakeClock()
        socket = FakeWebSocket([
            {"trnm": "PING", "seq": 1}, {"trnm": "PING", "seq": 2},
        ], clock=clock)
        provider, _, _ = kiwoom_provider(
            [socket], clock=clock, handshake_timeout_seconds=0.05, max_reconnects=0,
        )
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=1, poll_interval_seconds=1,
        ))
        self.assertEqual(socket.sent, [
            {"trnm": "LOGIN", "token": "synthetic-token"},
            {"trnm": "PING", "seq": 1}, {"trnm": "PING", "seq": 2},
        ])
        self.assertEqual(result["terminal_failure_category"], "handshake_timeout")

    def test_login_429_stops_without_reconnect_or_body_logging(self):
        socket = FakeWebSocket([
            {"trnm": "LOGIN", "return_code": "429", "return_msg": "rate limit private"},
        ])
        provider, connector, _ = kiwoom_provider([socket], max_reconnects=3)
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.1, poll_interval_seconds=1,
        ))
        self.assertEqual(connector.calls, 1)
        self.assertEqual(result["rate_limit_count"], 1)
        self.assertEqual(result["retry_count"], 0)
        self.assertFalse(result["trade_event_observation_started"])
        self.assertIsNone(result["no_trade_event_symbol_count"])
        self.assertIsNone(result["missing_trade_event_symbol_count"])
        self.assertNotIn("private", json.dumps(result))

    def test_registration_failure_stops_without_retry(self):
        socket = FakeWebSocket([
            {"trnm": "LOGIN", "return_code": "0"},
            {"trnm": "REG", "return_code": "100", "return_msg": "registration rejected"},
        ])
        provider, connector, _ = kiwoom_provider([socket], max_reconnects=2)
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=0.1, poll_interval_seconds=1,
        ))
        self.assertEqual(connector.calls, 1)
        self.assertEqual(result["registration_failure_count"], 1)
        self.assertEqual(result["api_error_count"], 1)
        self.assertEqual(result["retry_count"], 0)

    def test_registration_rate_limit_is_counted_without_saving_server_message(self):
        socket = FakeWebSocket([
            {"trnm": "LOGIN", "return_code": "0"},
            {"trnm": "REG", "return_code": "429", "return_msg": "rate limit private"},
        ])
        provider, connector, _ = kiwoom_provider([socket], max_reconnects=3)
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=1, poll_interval_seconds=1,
        ))
        self.assertEqual(connector.calls, 1)
        self.assertEqual(result["rate_limit_count"], 1)
        self.assertEqual(result["registration_failure_count"], 1)
        self.assertNotIn("private", json.dumps(result))

    def test_connection_drop_and_reconnect_are_counted(self):
        clock = FakeClock()
        first = FakeWebSocket(login_and_register(), clock=clock, close_error=OSError("fake close"))
        second = FakeWebSocket(login_and_register(), clock=clock, idle_step=0.1)
        provider, connector, _ = kiwoom_provider(
            [first, second], max_reconnects=1, clock=clock,
            backoff_initial_seconds=0.5, backoff_max_seconds=2,
        )
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=2, poll_interval_seconds=1,
        ))
        self.assertEqual(connector.calls, 2)
        self.assertEqual(result["connection_drop_count"], 1)
        self.assertEqual(result["reconnect_count"], 1)
        self.assertEqual(result["retry_waits_ms"], [500])

    def test_token_429_is_counted_and_does_not_open_socket(self):
        class RateLimited(Exception):
            status_code = 429

        provider, connector, _ = kiwoom_provider([FakeWebSocket([])])
        provider.token_provider = lambda: (_ for _ in ()).throw(RateLimited())
        result = asyncio.run(provider.collect(
            ("005930",), scope="T10", session_type="intraday",
            duration_seconds=1, poll_interval_seconds=1,
        ))
        self.assertEqual(connector.calls, 0)
        self.assertEqual(result["rate_limit_count"], 1)
        self.assertEqual(result["auth_failure_count"], 0)

    def test_registration_payload_preserves_input_order(self):
        symbols = ("005930", "000660", "035420")
        socket = FakeWebSocket(login_and_register())
        provider, _, _ = kiwoom_provider([socket])
        asyncio.run(provider.collect(
            symbols, scope="T10", session_type="intraday",
            duration_seconds=0, poll_interval_seconds=1,
        ))
        registration = next(message for message in socket.sent if message.get("trnm") == "REG")
        self.assertEqual(registration["data"][0]["item"], list(symbols))


class MetricTests(unittest.TestCase):
    def test_timestamp_formats_and_future_clock_skew(self):
        received = datetime(2026, 12, 16, 10, 0, tzinfo=KST)
        self.assertEqual(parse_source_timestamp("2026-12-16T01:00:00Z", received).astimezone(KST), received)
        self.assertEqual(parse_source_timestamp("100000", received, kind="kiwoom"),
                         datetime(2026, 12, 16, 10, 0, tzinfo=KST))
        self.assertEqual(parse_source_timestamp(100000, received, kind="kiwoom"),
                         datetime(2026, 12, 16, 10, 0, tzinfo=KST))
        self.assertEqual(parse_source_timestamp("20261216100000", received), received)
        epoch_ms = int(datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
        self.assertEqual(parse_source_timestamp(epoch_ms, received).astimezone(KST), received)
        future = received + timedelta(seconds=2)
        recorder = RunRecorder("toss_rest", ["005930"], received)
        recorder.record("005930", 70000, future.isoformat(), received_at=received, elapsed_ms=1)
        result = recorder.summary(10)
        self.assertEqual(result["timestamp_future_count"], 1)
        self.assertIsNone(result["data_age_ms_avg"])
        row = result["symbols"][0]
        self.assertEqual(row["first_source_timestamp_raw"], future.isoformat())
        self.assertEqual(row["last_source_timestamp_raw"], future.isoformat())
        self.assertEqual(row["source_receive_delta_ms_first"], -2000.0)
        self.assertEqual(row["source_receive_delta_ms_min"], -2000.0)
        self.assertEqual(result["source_receive_delta_ms_min"], -2000.0)

    def test_kiwoom_raw_clock_and_signed_receive_delta_are_preserved(self):
        started = datetime(2026, 12, 16, 10, 0, tzinfo=KST)
        recorder = RunRecorder("kiwoom_ws_0b", ["005930"], started)
        recorder.record(
            "005930", "+70000", "100000",
            received_at=started + timedelta(milliseconds=1100), elapsed_ms=1100,
            timestamp_kind="kiwoom",
        )
        recorder.record(
            "005930", "+70000", "100004",
            received_at=started + timedelta(milliseconds=2100), elapsed_ms=2100,
            timestamp_kind="kiwoom",
        )
        result = recorder.summary(2200)
        row = result["symbols"][0]
        self.assertEqual(row["first_source_timestamp_raw"], "100000")
        self.assertEqual(row["last_source_timestamp_raw"], "100004")
        self.assertEqual(row["source_receive_delta_ms_first"], 1100.0)
        self.assertEqual(row["source_receive_delta_ms_last"], -1900.0)
        self.assertEqual(row["source_receive_delta_ms_min"], -1900.0)
        self.assertEqual(row["source_receive_delta_ms_max"], 1100.0)
        self.assertEqual(row["source_receive_delta_sample_count"], 2)
        self.assertEqual(result["timestamp_future_count"], 1)
        self.assertEqual(result["data_age_ms_avg"], 1100.0)
        self.assertEqual(result["source_timestamp_date_basis"], "local_receive_date_for_HHMMSS")

    def test_first_observation_is_not_a_price_change(self):
        now = datetime(2026, 12, 16, 10, 0, tzinfo=KST)
        recorder = RunRecorder("toss_rest", ["005930"], now)
        recorder.record("005930", 70000, None, received_at=now, elapsed_ms=1)
        self.assertEqual(recorder.summary(10)["price_change_count"], 0)
        recorder.record("005930", 70100, None, received_at=now, elapsed_ms=2)
        self.assertEqual(recorder.summary(10)["price_change_count"], 1)


class CacheAndOutputTests(unittest.TestCase):
    def test_cache_replay_measures_local_read_separately_from_api(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = QuoteCache(Path(temp), ttl_seconds=300)
            result = {"symbols": [{
                "symbol": "005930", "status": "observed", "last_price": "70000",
                "source_timestamp": "2026-12-16T09:00:00+09:00",
                "last_received_at": "2026-12-16T09:00:01+09:00",
            }]}
            cache.store("toss_rest", "intraday", "T10", ("005930",), result)
            replay_at = datetime.now(KST) + timedelta(seconds=1)
            replay = cache.replay(
                "toss_rest", "intraday", "T10", ("005930",), now=replay_at,
            )
            row = replay["symbols"][0]
            self.assertEqual(row["original_received_at"], "2026-12-16T09:00:01+09:00")
            self.assertNotEqual(row["replay_at"], row["original_received_at"])
            self.assertGreaterEqual(row["data_age_ms_avg"], 1000)
            self.assertEqual(row["status"], "cache_hit")
            self.assertIsNone(replay["request_rtt_ms"])

    def test_expired_cache_is_not_counted_as_live_or_cache_hit(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = QuoteCache(Path(temp), ttl_seconds=60)
            cache.store("toss_rest", "intraday", "T10", ("005930",), {"symbols": [{
                "symbol": "005930", "status": "observed", "last_price": "70000",
                "source_timestamp": "2026-12-16T09:00:00+09:00",
                "last_received_at": "2026-12-16T09:00:01+09:00",
            }]})
            path = cache._path("toss_rest", "intraday", "T10", ("005930",))
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["cached_at"] = "2026-12-16T09:00:00+09:00"
            path.write_text(json.dumps(payload), encoding="utf-8")
            replay = cache.replay(
                "toss_rest", "intraday", "T10", ("005930",),
                now=datetime(2026, 12, 16, 10, 0, tzinfo=KST),
            )
            self.assertTrue(replay["cache_expired"])
            self.assertEqual(replay["cache_expired_symbol_count"], 1)
            self.assertEqual(replay["cache_hit_count"], 0)
            self.assertEqual(replay["symbols"][0]["status"], "cache_expired")
            self.assertIsNone(replay["snapshot_count"])

    def test_cache_schema_mismatch_is_a_miss(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = QuoteCache(Path(temp))
            cache.store("toss_rest", "intraday", "T10", ("005930",), {"symbols": []})
            path = cache._path("toss_rest", "intraday", "T10", ("005930",))
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["symbols_sha256"] = "wrong"
            path.write_text(json.dumps(payload), encoding="utf-8")
            replay = cache.replay("toss_rest", "intraday", "T10", ("005930",))
            self.assertEqual(replay["cache_miss_count"], 1)
            self.assertEqual(replay["api_call_count"], 0)

    def test_default_cli_cache_mode_writes_without_network(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            universe_path = root / "universe.json"
            write_universe(Universe.from_symbols([f"{n:06d}" for n in range(10)]), universe_path)
            validation = validate_session_label("after_hours", now=AFTER_HOURS)
            with patch("provider_benchmark.cli.validate_session_label", return_value=validation), \
                 patch("provider_benchmark.cli.load_live_adapters", side_effect=AssertionError("network path")):
                status = cli_main([
                    "run", "--universe", str(universe_path), "--session", "after_hours",
                    "--scopes", "10", "--mode", "cache", "--rounds", "1",
                    "--cache-dir", str(root / "cache"), "--output-dir", str(root / "results"),
                ])
            self.assertEqual(status, 0)
            files = list((root / "results" / "after_hours").glob("benchmark_*.json"))
            self.assertEqual(len(files), 1)
            result = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(result["run_mode"], "cache_replay")
            self.assertTrue(all(row["api_call_count"] == 0 for row in result["results"]))

    def test_live_cli_requires_explicit_confirmation_before_adapter_creation(self):
        with patch("provider_benchmark.cli.load_live_adapters") as live_loader:
            with self.assertRaises(SystemExit):
                cli_main(["run", "--universe", "missing.json", "--session", "intraday", "--mode", "live"])
        live_loader.assert_not_called()

    def test_cli_rejects_session_mismatch_before_loading_live_adapters(self):
        with patch("provider_benchmark.cli.validate_session_label", side_effect=ValueError("session mismatch")), \
             patch("provider_benchmark.cli.load_live_adapters") as live_loader:
            with self.assertRaises(SystemExit):
                cli_main(["run", "--universe", "missing.json", "--session", "intraday", "--mode", "live",
                          "--confirm-live-api"])
        live_loader.assert_not_called()

    def test_same_list_is_sent_to_toss_and_kiwoom_adapters(self):
        universe = Universe.from_symbols([f"{n:06d}" for n in range(100)])
        symbols = universe.select(10)
        toss_client = FakeTossClient({"prices": []})
        socket = FakeWebSocket(login_and_register())
        kiwoom, _, _ = kiwoom_provider([socket])
        payload = asyncio.run(run_suite(
            universe, [TossRestProvider(toss_client), kiwoom], scopes=(10,),
            session_type="intraday", duration_seconds=0, poll_interval_seconds=1,
            rounds=1, session_now=INTRADAY,
        ))
        sent_registration = next(msg for msg in socket.sent if msg.get("trnm") == "REG")
        self.assertEqual(toss_client.requested_symbols, [list(symbols)])
        self.assertEqual(sent_registration["data"][0]["item"], list(symbols))
        self.assertEqual(payload["results"][0]["symbol_sha256"], payload["results"][1]["symbol_sha256"])

    def test_result_writes_session_separated_json_and_csv(self):
        universe = Universe.from_symbols([f"{n:06d}" for n in range(100)])
        payload = asyncio.run(run_suite(
            universe, [FakeAsyncProvider("toss_rest"), FakeAsyncProvider("kiwoom_ws_0b")],
            scopes=(10,), session_type="after_hours", duration_seconds=0,
            poll_interval_seconds=1, rounds=1, session_now=AFTER_HOURS,
        ))
        with tempfile.TemporaryDirectory() as temp:
            paths = write_results(payload, temp)
            self.assertTrue(paths["json"].is_file())
            self.assertTrue(paths["summary_csv"].is_file())
            self.assertTrue(paths["symbols_csv"].is_file())
            self.assertEqual(paths["json"].parent.name, "after_hours")
            saved = json.loads(paths["json"].read_text(encoding="utf-8"))
            self.assertEqual(saved["results"][0]["scope_symbols"], list(universe.select(10)))
            with paths["summary_csv"].open(encoding="utf-8-sig", newline="") as fp:
                fields = next(csv.reader(fp))
            self.assertNotIn("received_ratio_pct", fields)
            self.assertIn("snapshot_coverage_pct", fields)
            self.assertIn("trade_event_symbol_coverage_pct", fields)
            with paths["symbols_csv"].open(encoding="utf-8-sig", newline="") as fp:
                detail_rows = list(csv.DictReader(fp))
            self.assertEqual(detail_rows[0]["round_id"], "R01")
            self.assertTrue(detail_rows[0]["provider_metric_type"])

    def test_all_scopes_use_identical_order_per_provider_and_alternate_execution_order(self):
        universe = Universe.from_symbols([f"{n:06d}" for n in range(100)])
        toss = FakeAsyncProvider("toss_rest")
        kiwoom = FakeAsyncProvider("kiwoom_ws_0b")
        payload = asyncio.run(run_suite(
            universe, [toss, kiwoom], scopes=(10, 30, 50, 100), session_type="intraday",
            duration_seconds=0, poll_interval_seconds=1, rounds=2, session_now=INTRADAY,
        ))
        order = [(item["round_id"], item["scope"], item["provider"])
                 for item in payload["provider_execution_order"]]
        self.assertEqual(order, [
            ("R01", "T10", "toss_rest"), ("R01", "T10", "kiwoom_ws_0b"),
            ("R01", "T30", "kiwoom_ws_0b"), ("R01", "T30", "toss_rest"),
            ("R01", "T50", "toss_rest"), ("R01", "T50", "kiwoom_ws_0b"),
            ("R01", "T100", "kiwoom_ws_0b"), ("R01", "T100", "toss_rest"),
            ("R02", "T10", "kiwoom_ws_0b"), ("R02", "T10", "toss_rest"),
            ("R02", "T30", "toss_rest"), ("R02", "T30", "kiwoom_ws_0b"),
            ("R02", "T50", "kiwoom_ws_0b"), ("R02", "T50", "toss_rest"),
            ("R02", "T100", "toss_rest"), ("R02", "T100", "kiwoom_ws_0b"),
        ])
        for index in (0, 4, 8, 12):
            left, right = payload["results"][index:index + 2]
            self.assertEqual(left["scope_symbols"], right["scope_symbols"])
            self.assertEqual(left["symbol_sha256"], right["symbol_sha256"])

    def test_session_label_rejects_obvious_mismatch_and_marks_calendar_unverified(self):
        with self.assertRaisesRegex(ValueError, "정규장"):
            validate_session_label("after_hours", now=INTRADAY)
        with self.assertRaisesRegex(ValueError, "intraday"):
            validate_session_label("intraday", now=AFTER_HOURS)
        context = validate_session_label("intraday", now=INTRADAY)
        self.assertEqual(context["market_state"], "unverified")
        self.assertFalse(context["market_calendar_checked"])


class TossClientIsolationTests(unittest.TestCase):
    class HttpStatusError(Exception):
        def __init__(self, response):
            super().__init__("synthetic HTTP status error")
            self.response = response

    class Response:
        def __init__(self, payload, status=200):
            self.payload = payload
            self.status_code = status
            self.headers = {}
            self.ok = status < 400

        def json(self):
            return self.payload

        def raise_for_status(self):
            if not self.ok:
                raise TossClientIsolationTests.HttpStatusError(self)

    class Session:
        def __init__(self, posts, gets):
            self.posts = list(posts)
            self.gets = list(gets)
            self.calls = []

        def post(self, url, **kwargs):
            self.calls.append(("POST", url, kwargs))
            return self.posts.pop(0)

        def get(self, url, **kwargs):
            self.calls.append(("GET", url, kwargs))
            return self.gets.pop(0)

    @staticmethod
    def import_toss_client():
        scripts = str(ROOT / "project1" / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from toss_client import TossClient
        return TossClient

    def test_actual_toss_client_uses_mock_http_and_temporary_limiter_db(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [self.Response({"result": [{
                    "symbol": "005930", "lastPrice": "70000",
                    "timestamp": "2026-12-16T01:00:00Z",
                }]})],
            )
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                result = asyncio.run(TossRestProvider(client).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=0, poll_interval_seconds=1,
                ))
            self.assertEqual(result["snapshot_count"], 1)
            self.assertEqual(len(session.calls), 2)
            self.assertIn("/oauth2/token", session.calls[0][1])
            self.assertIn("/api/v1/prices", session.calls[1][1])
            self.assertEqual(session.calls[1][2]["params"]["symbols"], "005930")
            self.assertTrue(db_path.is_file())
            con = sqlite3.connect(db_path)
            try:
                event_count = con.execute("SELECT COUNT(*) FROM request_events").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(event_count, 2)
            self.assertNotIn("synthetic-token", json.dumps(result))
            self.assertNotIn("synthetic-secret", json.dumps(result))

    def test_mock_oauth_failure_is_sanitized_and_never_calls_price_endpoint(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"error": "invalid", "private": "synthetic-private-value"})],
                [],
            )
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    result = asyncio.run(TossRestProvider(client).collect(
                        ("005930",), scope="T10", session_type="intraday",
                        duration_seconds=0, poll_interval_seconds=1,
                    ))
            serialized = json.dumps(result) + output.getvalue()
            self.assertEqual(result["api_error_count"], 1)
            self.assertEqual(result["final_error_status"], "AUTH_FAILED")
            self.assertEqual(result["final_http_endpoint"], "oauth")
            self.assertEqual(result["request_attempt_count"], 0)
            self.assertEqual(result["oauth_request_attempt_count"], 1)
            self.assertEqual(result["collection_status"], "COLLECTION_ABORTED")
            self.assertEqual(len(session.calls), 1)
            self.assertNotIn("synthetic-private-value", serialized)
            self.assertNotIn("synthetic-secret", serialized)
            self.assertNotIn("synthetic-token", serialized)

    def test_mock_http_500_is_counted_and_response_body_is_not_saved(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [self.Response({"private": "synthetic-response-body"}, status=500)],
            )
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                result = asyncio.run(TossRestProvider(client).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=0, poll_interval_seconds=1,
                ))
            self.assertEqual(result["api_error_count"], 1)
            self.assertEqual(result["rate_limit_count"], 0)
            self.assertEqual(result["final_error_status"], "REQUEST_FAILED")
            self.assertEqual(result["final_http_status"], 500)
            self.assertNotIn("synthetic-response-body", json.dumps(result))

    def test_mock_toss_429_retry_uses_client_and_stays_sanitized(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [
                    self.Response({"error": "rate-limited", "private": "synthetic-private"}, status=429),
                    self.Response({"result": [{"symbol": "005930", "lastPrice": 70000}]}),
                ],
            )
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                client.rate_limiter.apply_429_cooldown = lambda _group, _seconds: None
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    result = asyncio.run(TossRestProvider(client).collect(
                        ("005930",), scope="T10", session_type="intraday",
                        duration_seconds=0, poll_interval_seconds=1,
                    ))
            serialized = json.dumps(result) + output.getvalue()
            self.assertEqual(result["snapshot_count"], 1)
            self.assertEqual(result["rate_limit_count"], 1)
            self.assertEqual(result["request_rtt_sample_count"], 2)
            self.assertEqual(result["request_attempt_count"], 2)
            self.assertEqual(result["retry_count"], 1)
            self.assertIsNotNone(result["retry_wait_ms"])
            self.assertEqual(result["final_http_status"], 200)
            metric = client.request_metrics[-1]
            self.assertEqual(metric["request_attempt_count"], 2)
            self.assertEqual(metric["retry_count"], 1)
            self.assertIsNotNone(metric["retries"][0]["actual_wait_seconds"])
            self.assertEqual(sum(call[0] == "GET" for call in session.calls), 2)
            self.assertNotIn("synthetic-private", serialized)
            self.assertNotIn("synthetic-token", serialized)
            self.assertNotIn("synthetic-secret", serialized)

    def test_mock_network_failure_is_counted_and_stops_polling(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [],
            )
            clock = FakeClock()
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                session.get = Mock(side_effect=ConnectionError("synthetic private network detail"))
                result = asyncio.run(TossRestProvider(
                    client, clock=clock, wall_clock=fixed_wall_clock(clock),
                    sleeper=lambda seconds: clock.advance(seconds),
                ).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=5, poll_interval_seconds=0.1,
                ))
            self.assertEqual(result["final_error_status"], "NETWORK_ERROR")
            self.assertEqual(result["request_attempt_count"], 3)
            self.assertEqual(result["retry_count"], 2)
            self.assertEqual(result["network_retry_count"], 2)
            self.assertEqual(result["network_retry_wait_ms"], 1500)
            self.assertEqual(result["api_error_count"], 3)
            self.assertEqual(result["connection_failure_count"], 3)
            self.assertEqual(result["collection_status"], "COLLECTION_ABORTED")
            self.assertEqual(len(client.request_metrics), 3)
            self.assertEqual(client.request_metrics[0]["attempt_details"][0]["error_type"], "ConnectionError")
            self.assertNotIn("synthetic private network detail", json.dumps(result))

    def test_transient_network_error_retries_once_then_recovers(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [],
            )
            clock = FakeClock()
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                session.get = Mock(side_effect=[
                    ConnectionError("synthetic transient failure"),
                    self.Response({"result": [{"symbol": "005930", "lastPrice": 70000}]}),
                ])
                result = asyncio.run(TossRestProvider(
                    client, clock=clock, wall_clock=fixed_wall_clock(clock),
                    sleeper=lambda seconds: clock.advance(seconds),
                ).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=0.1, poll_interval_seconds=0.1,
                ))
            self.assertEqual(result["snapshot_count"], 1)
            self.assertEqual(result["api_error_count"], 1)
            self.assertEqual(result["connection_failure_count"], 1)
            self.assertIsNone(result["final_error_status"])
            self.assertEqual(result["request_attempt_count"], 2)
            self.assertEqual(result["retry_count"], 1)
            self.assertEqual(result["network_retry_count"], 1)
            self.assertEqual(result["network_retry_wait_ms"], 500)
            self.assertEqual(result["retry_wait_ms"], 500)
            self.assertEqual(session.get.call_count, 2)

    def test_shared_token_cache_is_not_misreported_as_oauth_refresh(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session([], [])
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.get_or_refresh_token = lambda _key, _fetch: (
                    "synthetic-token", time.time() + 600,
                )
                self.assertEqual(client.token(), "synthetic-token")
            self.assertEqual(client.token_metrics[-1]["source"], "shared_token_store")
            self.assertEqual(
                client.token_metrics[-1]["refresh_fetch"]["oauth_request_attempt_count"], 0,
            )
            self.assertEqual(session.calls, [])

    def test_oauth_auth_failure_stops_polling_before_any_price_get(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"error": "unauthorized", "private": "oauth-body"}, status=401)],
                [self.Response({"result": []})],
            )
            clock = FakeClock()
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                result = asyncio.run(TossRestProvider(
                    client, clock=clock, wall_clock=fixed_wall_clock(clock),
                    sleeper=lambda seconds: clock.advance(seconds),
                ).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=5, poll_interval_seconds=0.1,
                ))
            self.assertEqual(result["final_error_status"], "AUTH_FAILED")
            self.assertEqual(result["final_http_status"], 401)
            self.assertEqual(result["request_attempt_count"], 0)
            self.assertEqual(len(session.calls), 1)
            self.assertEqual(session.calls[0][0], "POST")
            self.assertNotIn("oauth-body", json.dumps(result))

    def test_price_401_stops_polling_without_reusing_bad_token(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [self.Response({"private": "price-body"}, status=401),
                 self.Response({"result": [{"symbol": "005930", "lastPrice": 70000}]})],
            )
            clock = FakeClock()
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                result = asyncio.run(TossRestProvider(
                    client, clock=clock, wall_clock=fixed_wall_clock(clock),
                    sleeper=lambda seconds: clock.advance(seconds),
                ).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=5, poll_interval_seconds=0.1,
                ))
            self.assertEqual(result["final_error_status"], "AUTH_FAILED")
            self.assertEqual(result["request_attempt_count"], 1)
            self.assertEqual(result["retry_count"], 0)
            self.assertEqual(sum(call[0] == "GET" for call in session.calls), 1)
            self.assertNotIn("price-body", json.dumps(result))

    def test_oauth_400_error_response_is_classified_as_auth_failure(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            session = self.Session(
                [self.Response({"error": "invalid_client", "private": "oauth-400-body"}, status=400)],
                [self.Response({"result": []})],
            )
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                result = asyncio.run(TossRestProvider(client).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=5, poll_interval_seconds=0.1,
                ))
            self.assertEqual(result["final_error_status"], "AUTH_FAILED")
            self.assertEqual(result["final_http_status"], 400)
            self.assertEqual(result["final_http_endpoint"], "oauth")
            self.assertEqual(len(session.calls), 1)
            self.assertNotIn("oauth-400-body", json.dumps(result))

    def test_final_429_stops_polling_and_exposes_actual_retry_metrics(self):
        TossClient = self.import_toss_client()
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "isolated-limiter.sqlite3"
            rate_limited = self.Response(
                {"error": "rate-limited", "private": "429-body"}, status=429,
            )
            rate_limited.headers = {"Retry-After": "0.5"}
            session = self.Session(
                [self.Response({"access_token": "synthetic-token", "expires_in": 3600})],
                [rate_limited, rate_limited, rate_limited, rate_limited],
            )
            clock = FakeClock()
            with patch.dict(os.environ, {
                "TOSS_RATE_LIMIT_DB": str(db_path),
                "TOSS_RATE_MIN_INTERVAL_SECONDS": "0",
            }, clear=False), patch("toss_client.MAX_429_RETRIES", 1):
                client = TossClient("synthetic-client", "synthetic-secret", session=session)
                client.rate_limiter.acquire = lambda _group: 0.0
                client.rate_limiter.apply_429_cooldown = lambda _group, _seconds: None
                result = asyncio.run(TossRestProvider(
                    client, clock=clock, wall_clock=fixed_wall_clock(clock),
                    sleeper=lambda seconds: clock.advance(seconds),
                ).collect(
                    ("005930",), scope="T10", session_type="intraday",
                    duration_seconds=5, poll_interval_seconds=0.1,
                ))
            self.assertEqual(result["final_error_status"], "RATE_LIMITED")
            self.assertEqual(result["final_http_status"], 429)
            self.assertEqual(result["request_attempt_count"], 2)
            self.assertEqual(result["retry_count"], 1)
            self.assertIsNotNone(result["retry_wait_ms"])
            self.assertGreaterEqual(result["cooldown_scheduled_ms"], 500)
            self.assertEqual(result["retry_after_seconds"], 0.5)
            self.assertEqual(sum(call[0] == "GET" for call in session.calls), 2)
            self.assertEqual(result["collection_status"], "COLLECTION_ABORTED")
            self.assertNotIn("429-body", json.dumps(result))


class FakeAsyncProvider:
    def __init__(self, name):
        self.name = name
        self.received_symbols = []

    async def collect(self, symbols, *, scope, session_type, duration_seconds, poll_interval_seconds):
        self.received_symbols.append((scope, tuple(symbols)))
        return {
            "provider": self.name,
            "provider_metric_type": "rest_price_snapshot" if self.name == "toss_rest" else "websocket_trade_event",
            "session_type": session_type,
            "scope": scope,
            "run_mode": "cache_replay",
            "requested_symbol_count": len(symbols),
            "observed_symbol_count": 0,
            "symbols": [{"symbol": symbol, "status": "no_observation"} for symbol in symbols],
            "started_at": datetime.now(KST).isoformat(timespec="milliseconds"),
        }


if __name__ == "__main__":
    unittest.main()
