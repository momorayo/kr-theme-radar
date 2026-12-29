from __future__ import annotations

import json
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
WEB = Path(__file__).resolve().parents[1] / "web"

STATE = {
    "running": False,
    "message": "분석 범위를 선택하세요.",
    "error": None,
    "result": None,
    "scope": None,
}
LOCK = threading.Lock()
CACHE = None
MEMBER_GENERATION = 0
ANALYSIS_STARTED_MONOTONIC = None
MEMBER_RETURN_STATE = {"running": False, "done": 0, "total": 0, "success": 0, "scope": None, "message": "대기 중"}
ADMIN_STATE = {
    "running": False, "kind": None, "stage": None, "done": 0, "total": 0,
    "success": 0, "failed": 0, "message": "관리 작업 대기 중", "error": None, "result": None,
}

def _load_previous_close_history():
    try:
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from admin_manager import load_previous_close_history
        return load_previous_close_history()
    except Exception as exc:
        print(f"[P2-ADMIN] previous-close history load failed: {exc}", flush=True)
        return None


ADMIN_STATE["previous_close_history"] = _load_previous_close_history()




def _classify_member_structure(returns: dict) -> dict:
    """Mirror P3 v0.6.x breadth/concentration rules for the P2 theme badge."""
    values = [
        {"code": str(code), "change_pct": float(item["change_pct"])}
        for code, item in returns.items()
        if item.get("change_pct") is not None
    ]
    if not values:
        return {"member_classification": "DATA_UNAVAILABLE", "member_classification_badge": "미판정",
                "member_classification_label": "판정 불가", "member_median_return": None}
    ordered = sorted(values, key=lambda row: row["change_pct"], reverse=True)
    changes = sorted(row["change_pct"] for row in values)
    rising = [row for row in values if row["change_pct"] > 0]
    n = len(changes)
    median_value = changes[n // 2] if n % 2 else (changes[n // 2 - 1] + changes[n // 2]) / 2
    without_top = sorted(row["change_pct"] for row in ordered[1:])
    if without_top:
        m = len(without_top)
        ex_top_median = without_top[m // 2] if m % 2 else (without_top[m // 2 - 1] + without_top[m // 2]) / 2
    else:
        ex_top_median = None
    positive = sorted(row["change_pct"] for row in rising)
    positive_sum = sum(positive)
    top1_share = ordered[0]["change_pct"] / positive_sum if positive_sum > 0 else None
    gini = None
    if positive_sum > 0:
        count = len(positive)
        weighted = sum((i + 1) * value for i, value in enumerate(positive))
        gini = max(0.0, min(1.0, 2.0 * weighted / (count * positive_sum) - (count + 1) / count))
    concentration_high = (top1_share is not None and top1_share >= 0.60) or (gini is not None and gini >= 0.55)
    breadth_ok = len(rising) > n / 2 and median_value > 0
    if not rising:
        classification, badge, label = "NO_BROAD_RISE", "상승 없음", "상승 종목 없음"
    elif concentration_high and len(rising) > 1:
        classification, badge, label = "SINGLE_STOCK_LED", "단일", "단일 종목 주도"
    elif len(rising) == 1:
        classification, badge, label = "INDIVIDUAL_STOCK_LED", "개별", "개별 종목 상승"
    elif breadth_ok and ex_top_median is not None and ex_top_median > 0:
        classification, badge, label = "THEME_WIDE", "테마", "테마 전반 상승"
    elif breadth_ok:
        classification, badge, label = "MIXED", "혼합", "혼합형 상승"
    else:
        classification, badge, label = "INDIVIDUAL_STOCK_LED", "개별", "개별 종목 상승"
    return {
        "member_classification": classification,
        "member_classification_badge": badge,
        "member_classification_label": label,
        "member_median_return": round(median_value, 4),
    }


def summarize_member_returns(returns: dict, requested_count: int) -> dict:
    """Aggregate successfully calculated returns and classify their breadth like P3."""
    values = [
        float(item["change_pct"])
        for item in returns.values()
        if item.get("change_pct") is not None
    ]
    up_count = sum(1 for value in values if value > 0)
    down_count = sum(1 for value in values if value < 0)
    flat_count = sum(1 for value in values if value == 0)
    success_count = len(values)
    summary = {
        "member_mean_return": round(sum(values) / success_count, 4) if success_count else None,
        "up_ratio": round(up_count / success_count * 100, 4) if success_count else None,
        "return_success_count": success_count,
        "up_count": up_count,
        "down_count": down_count,
        "flat_count": flat_count,
        "return_missing_count": max(0, requested_count - success_count),
    }
    summary.update(_classify_member_structure(returns))
    return summary

def run_analysis(scope: str) -> dict:
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from analyzer import analyze
    return analyze(scope)


def _apply_member_returns(result: dict, returns: dict) -> tuple[int, int]:
    """Merge symbol returns into every theme and refresh per-theme summaries."""
    total_members = 0
    total_success = 0
    for theme in result.get("themes", []):
        members = theme.get("members", [])
        touched = False
        for member in members:
            symbol = str(member.get("code", ""))
            item = returns.get(symbol)
            if item is None:
                continue
            touched = True
            member.update({
                "change_pct": item.get("change_pct"),
                "return_status": item.get("status"),
                "previous_close": item.get("previous_close"),
                "previous_session": item.get("previous_session"),
            })
        total_members += len(members)
        if not touched:
            total_success += sum(
                1 for member in members if member.get("change_pct") is not None
            )
            continue
        summary = summarize_member_returns(
            {str(m.get("code")): {"change_pct": m.get("change_pct")} for m in members},
            len(members),
        )
        theme.update(summary)
        total_success += summary["return_success_count"]
    return total_members, total_success

def _background_member_returns(generation: int, scope: str):
    """Collect unique symbols in small batches; ranking remains available immediately."""
    global CACHE
    started = time.perf_counter()
    try:
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from member_return_collector import MAX_CANDLE_WORKERS, collect_member_returns
        from toss_client import TossClient

        with LOCK:
            if generation != MEMBER_GENERATION or CACHE is None:
                return
            themes = list(CACHE.get("themes", []))
            quote_map = {}
            for theme in themes:
                for member in theme.get("members", []):
                    symbol = str(member.get("code", "")).strip()
                    if symbol and symbol not in quote_map:
                        quote_map[symbol] = {
                            "price": member.get("price"),
                            "timestamp": member.get("timestamp"),
                            "source_timestamp": member.get("source_timestamp", member.get("timestamp")),
                            "received_at": member.get("received_at"),
                            "currency": member.get("currency", "KRW"),
                            "change_pct": member.get("change_pct"),
                            "change_pct_source": member.get("change_pct_source"),
                            "previous_close": member.get("previous_close"),
                            "quote_provider": member.get("quote_provider"),
                            "quote_status": member.get("quote_status"),
                        }
            symbols = list(quote_map)
            MEMBER_RETURN_STATE.update({
                "running": bool(symbols), "done": 0, "total": len(symbols),
                "success": 0, "scope": scope,
                "message": f"구성 종목 등락률 자동 집계 준비 · {len(symbols)}종목",
            })
        if not symbols:
            with LOCK:
                MEMBER_RETURN_STATE.update({"running": False, "message": "집계할 구성 종목이 없습니다."})
            return

        all_returns = {}
        return_metrics = {
            "cache_hit_symbol_count": 0,
            "cold_symbol_count": 0,
            "candle_lookup_symbol_count": 0,
            "direct_rate_symbol_count": 0,
            "ls_direct_rate_symbol_count": 0,
            "ls_previous_close_symbol_count": 0,
            "cache_read_seconds": 0.0,
            "previous_close_lookup_seconds": 0.0,
            "return_calculation_seconds": 0.0,
            "theme_summary_apply_seconds": 0.0,
        }
        # Progress/cancellation chunks only. Candle lookups remain one symbol
        # per REST request; bounded workers share TossClient's limiter DB.
        batch_size = 25
        executor = ThreadPoolExecutor(
            max_workers=MAX_CANDLE_WORKERS,
            thread_name_prefix="p2-candle",
        )
        try:
            for offset in range(0, len(symbols), batch_size):
                with LOCK:
                    if generation != MEMBER_GENERATION or CACHE is None:
                        print(f"[P2-MEMBER-AUTO] cancelled scope={scope} done={offset}", flush=True)
                        return
                batch_symbols = symbols[offset:offset + batch_size]
                batch = {symbol: quote_map[symbol] for symbol in batch_symbols}
                batch_metrics = {}
                batch_returns = collect_member_returns(
                    batch,
                    executor=executor,
                    client_factory=TossClient,
                    metrics=batch_metrics,
                )
                all_returns.update(batch_returns)
                for key in (
                    "cache_hit_symbol_count", "cold_symbol_count", "candle_lookup_symbol_count",
                    "direct_rate_symbol_count", "ls_direct_rate_symbol_count", "ls_previous_close_symbol_count",
                    "cache_read_seconds", "previous_close_lookup_seconds", "return_calculation_seconds",
                ):
                    return_metrics[key] += batch_metrics.get(key, 0)
                with LOCK:
                    if generation != MEMBER_GENERATION or CACHE is None:
                        return
                    summary_started = time.perf_counter()
                    _apply_member_returns(CACHE, batch_returns)
                    return_metrics["theme_summary_apply_seconds"] += time.perf_counter() - summary_started
                    done = min(offset + len(batch_symbols), len(symbols))
                    success = sum(1 for x in all_returns.values() if x.get("change_pct") is not None)
                    failed = done - success
                    MEMBER_RETURN_STATE.update({
                        "running": done < len(symbols), "done": done, "total": len(symbols),
                        "success": success, "failed": failed, "scope": scope,
                        **return_metrics,
                        "message": (
                            f"구성 종목 등락률 집계 중 · {done}/{len(symbols)} · 성공 {success} · 실패 {failed} "
                            f"· LS 제공 등락률 {return_metrics['ls_direct_rate_symbol_count']} · "
                            f"전일종가 포함 {return_metrics['ls_previous_close_symbol_count']} · "
                            f"캐시 재사용 {return_metrics['cache_hit_symbol_count']} · 추가 조회 {return_metrics['candle_lookup_symbol_count']}"
                        ),
                    })
                print(f"[P2-MEMBER-AUTO] scope={scope} progress={done}/{len(symbols)} success={success}", flush=True)
        finally:
            executor.shutdown(wait=True, cancel_futures=True)

        with LOCK:
            if generation == MEMBER_GENERATION and CACHE is not None:
                member_elapsed = time.perf_counter() - started
                analysis_elapsed = (
                    time.perf_counter() - ANALYSIS_STARTED_MONOTONIC
                    if ANALYSIS_STARTED_MONOTONIC is not None else None
                )
                timing_update = {
                    "member_return_processing_seconds": member_elapsed,
                    "analysis_complete_seconds": analysis_elapsed,
                    **return_metrics,
                }
                CACHE.setdefault("timings", {}).update(timing_update)
                state_result = dict(STATE.get("result") or {})
                state_result.update(timing_update)
                STATE["result"] = state_result
                status_counts = {}
                for item in all_returns.values():
                    status = item.get("status") or "unknown"
                    status_counts[status] = status_counts.get(status, 0) + 1
                MEMBER_RETURN_STATE.update({
                    "running": False, "done": len(symbols), "total": len(symbols),
                    "success": sum(1 for x in all_returns.values() if x.get("change_pct") is not None),
                    "failed": sum(1 for x in all_returns.values() if x.get("change_pct") is None),
                    "status_counts": status_counts,
                    "scope": scope,
                    **return_metrics,
                    "message": f"구성 종목 등락률 집계 완료 · {len(symbols)}종목",
                })
        print(f"[P2-MEMBER-AUTO] COMPLETE scope={scope} stocks={len(symbols)} elapsed={time.perf_counter()-started:.2f}s", flush=True)
    except Exception as exc:
        with LOCK:
            if generation == MEMBER_GENERATION:
                MEMBER_RETURN_STATE.update({"running": False, "message": f"구성 종목 등락률 자동 집계 실패: {exc}"})
        print(f"[P2-MEMBER-AUTO] FAILED scope={scope} error={exc}", flush=True)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, fmt, *args):
        print("[P2-SERVER] " + (fmt % args), flush=True)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/api/health":
            self.send_json({"ok": True, "service": "kr-theme-radar-p2", "port": 8766})
            return
        if route == "/api/results":
            with LOCK:
                result = CACHE
            if result is None:
                self.send_json({
                    "available": False,
                    "message": "T10·T30·T50·ALL 중 분석 범위를 선택해 실행하세요.",
                })
            else:
                self.send_json(result)
            return
        if route == "/api/status":
            with LOCK:
                state = dict(STATE)
            self.send_json(state)
            return
        if route == "/api/member-return-status":
            with LOCK:
                state = dict(MEMBER_RETURN_STATE)
            self.send_json(state)
            return
        if route == "/api/admin/status":
            try:
                scripts_dir = str(Path(__file__).resolve().parent)
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                from admin_manager import daily_cache_info
                with LOCK:
                    state = dict(ADMIN_STATE)
                state["daily_return_cache"] = daily_cache_info()
                self.send_json(state)
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
            return
        if route == "/api/admin/cache-info":
            try:
                scripts_dir = str(Path(__file__).resolve().parent)
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                from admin_manager import daily_cache_info
                self.send_json(daily_cache_info())
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
            return
        if route == "/":
            self.path = "/performance.html"
        super().do_GET()

    def do_POST(self):
        global CACHE, MEMBER_GENERATION, ANALYSIS_STARTED_MONOTONIC
        route = urlparse(self.path).path

        if route in {"/api/admin/theme-refresh", "/api/admin/previous-closes"}:
            with LOCK:
                if STATE["running"] or MEMBER_RETURN_STATE.get("running") or ADMIN_STATE.get("running"):
                    self.send_json({"error": "다른 P2 분석 또는 관리 작업이 진행 중입니다."}, 409)
                    return
                kind = "theme_refresh" if route.endswith("theme-refresh") else "previous_closes"
                ADMIN_STATE.update({
                    "running": True, "kind": kind, "stage": "starting", "done": 0, "total": 0,
                    "success": 0, "failed": 0, "message": "관리 작업을 시작합니다.",
                    "error": None, "result": None,
                })

            def admin_progress(value, done=None, total=None):
                if isinstance(value, dict):
                    update = dict(value)
                else:
                    update = {"message": str(value), "done": done or 0, "total": total or 0}
                with LOCK:
                    if ADMIN_STATE.get("running") and ADMIN_STATE.get("kind") == kind:
                        ADMIN_STATE.update(update)

            def admin_worker():
                admin_started = time.perf_counter()
                try:
                    scripts_dir = str(Path(__file__).resolve().parent)
                    if scripts_dir not in sys.path:
                        sys.path.insert(0, scripts_dir)
                    import admin_manager
                    if kind == "theme_refresh":
                        result = admin_manager.refresh_theme_master(admin_progress)
                    else:
                        result = admin_manager.prefetch_previous_closes(admin_progress)
                        history = {
                            "status": "success",
                            "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
                            "universe_symbol_count": result.get("universe_symbol_count", 0),
                            "success_count": result.get("success_count", 0),
                            "failed_count": result.get("failed_count", 0),
                            "total_seconds": result.get("total_seconds", 0),
                        }
                        admin_manager.save_previous_close_history(history)
                        result["completed_at"] = history["completed_at"]
                        with LOCK:
                            ADMIN_STATE["previous_close_history"] = history
                    with LOCK:
                        ADMIN_STATE.update({
                            "running": False, "stage": "complete", "result": result,
                            "error": None,
                            "message": "테마 마스터 갱신 완료" if kind == "theme_refresh" else "전일 종가 사전 수집 완료",
                        })
                except Exception as exc:
                    if kind == "previous_closes":
                        history = {
                            "status": "failed",
                            "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
                            "universe_symbol_count": int(ADMIN_STATE.get("total") or 0),
                            "success_count": int(ADMIN_STATE.get("success") or 0),
                            "failed_count": int(ADMIN_STATE.get("failed") or 0),
                            "total_seconds": round(time.perf_counter() - admin_started, 4),
                            "error": str(exc),
                        }
                        try:
                            admin_manager.save_previous_close_history(history)
                            with LOCK:
                                ADMIN_STATE["previous_close_history"] = history
                        except Exception as persist_exc:
                            print(f"[P2-ADMIN] history save failed: {persist_exc}", flush=True)
                    with LOCK:
                        ADMIN_STATE.update({
                            "running": False, "stage": "failed", "error": str(exc),
                            "message": "관리 작업 실패 — 확보된 데이터는 유지했습니다.",
                        })
                    print(f"[P2-ADMIN] kind={kind} failed: {exc}", flush=True)

            threading.Thread(target=admin_worker, name=f"p2-admin-{kind}", daemon=True).start()
            self.send_json({"ok": True, "kind": kind, "message": "관리 작업을 시작했습니다."}, 202)
            return

        if route == "/api/admin/cache-clear":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 4096:
                    raise ValueError("요청 크기가 올바르지 않습니다.")
                payload = json.loads(self.rfile.read(length) or b"{}")
                confirmed_count = payload.get("confirmed_count")
                if not isinstance(confirmed_count, int) or confirmed_count < 0:
                    raise ValueError("캐시 삭제 확인 정보가 필요합니다.")
                if payload.get("confirm") != "DELETE_PREVIOUS_CLOSE_CACHE":
                    raise ValueError("사용자 확인 값이 없습니다.")
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            with LOCK:
                if STATE["running"] or MEMBER_RETURN_STATE.get("running") or ADMIN_STATE.get("running"):
                    self.send_json({"error": "다른 P2 분석 또는 관리 작업이 진행 중입니다."}, 409)
                    return
                ADMIN_STATE.update({
                    "running": True, "kind": "cache_clear", "stage": "deleting",
                    "message": "전일 종가 캐시 삭제 및 검증 중", "error": None, "result": None,
                })
            try:
                scripts_dir = str(Path(__file__).resolve().parent)
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                from admin_manager import clear_daily_return_cache
                result = clear_daily_return_cache(confirmed_count=confirmed_count)
                if not result["verified_empty"]:
                    raise RuntimeError(f"전일 종가 캐시 {result['remaining_count']}개가 남아 있습니다.")
                with LOCK:
                    ADMIN_STATE.update({
                        "running": False, "stage": "complete", "result": result,
                        "message": f"전일 종가 캐시 삭제 완료 · {result['deleted_count']}개 삭제 · 잔여 0개",
                    })
                self.send_json({"ok": True, "result": result})
            except ValueError as exc:
                with LOCK:
                    ADMIN_STATE.update({"running": False, "stage": "failed", "error": str(exc), "message": str(exc)})
                self.send_json({"error": str(exc)}, 409)
            except Exception as exc:
                with LOCK:
                    ADMIN_STATE.update({"running": False, "stage": "failed", "error": str(exc), "message": "전일 종가 캐시 삭제 실패"})
                self.send_json({"error": str(exc)}, 500)
            return

        if route == "/api/member-returns":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 4096:
                    raise ValueError("요청 크기가 올바르지 않습니다.")
                payload = json.loads(self.rfile.read(length) or b"{}")
                theme_code = str(payload.get("theme_code", "")).strip()
                if not theme_code:
                    raise ValueError("테마 코드가 필요합니다.")
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self.send_json({"error": str(exc)}, 400)
                return

            with LOCK:
                cached_result = CACHE
                if STATE["running"] or ADMIN_STATE.get("running"):
                    self.send_json({"error": "기본 분석 또는 관리 작업이 진행 중입니다. 완료 후 다시 시도하세요."}, 409)
                    return
            if not cached_result:
                self.send_json({"error": "먼저 T10/T30/T50/ALL 분석을 실행하세요."}, 409)
                return
            theme = next((x for x in cached_result.get("themes", [])
                          if str(x.get("code")) == theme_code), None)
            if theme is None:
                self.send_json({"error": "현재 분석 결과에서 테마를 찾을 수 없습니다."}, 404)
                return

            with LOCK:
                if MEMBER_RETURN_STATE.get("running"):
                    current_theme = next((x for x in CACHE.get("themes", [])
                                          if str(x.get("code")) == theme_code), None) if CACHE else None
                    if current_theme is not None:
                        current_returns = {
                            str(m.get("code")): {
                                "change_pct": m.get("change_pct"),
                                "status": m.get("return_status", "pending"),
                                "previous_close": m.get("previous_close"),
                                "previous_session": m.get("previous_session"),
                            } for m in current_theme.get("members", [])
                        }
                        summary = summarize_member_returns(current_returns, len(current_theme.get("members", [])))
                        self.send_json({
                            "theme_code": theme_code, "returns": current_returns,
                            "requested_count": len(current_theme.get("members", [])),
                            "success_count": summary["return_success_count"],
                            "summary": summary, "pending": True,
                        })
                        return
                if STATE["running"] or ADMIN_STATE.get("running"):
                    self.send_json({"error": "기본 분석 또는 관리 작업이 진행 중입니다. 완료 후 다시 시도하세요."}, 409)
                    return
                detail_members = theme.get("members", [])
                MEMBER_RETURN_STATE.update({
                    "running": True, "done": 0, "total": len(detail_members), "success": 0,
                    "failed": 0, "scope": cached_result.get("scope"),
                    "message": f"테마 구성 종목 등락률 조회 중 · {theme_code}",
                })

            try:
                scripts_dir = str(Path(__file__).resolve().parent)
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                from member_return_collector import collect_member_returns
                members = detail_members
                quotes = {
                    str(m.get("code")): {
                        "price": m.get("price"),
                        "timestamp": m.get("timestamp"),
                        "source_timestamp": m.get("source_timestamp", m.get("timestamp")),
                        "received_at": m.get("received_at"),
                        "currency": m.get("currency", "KRW"),
                        "change_pct": m.get("change_pct"),
                        "change_pct_source": m.get("change_pct_source"),
                        "previous_close": m.get("previous_close"),
                        "quote_provider": m.get("quote_provider"),
                    }
                    for m in members
                }
                returns = collect_member_returns(quotes)
                summary = summarize_member_returns(returns, len(members))
                success_count = summary["return_success_count"]
                # Keep the computed summary in the in-memory P2 result so the ranking
                # table and subsequent /api/results reads show the same values.
                with LOCK:
                    if CACHE is not None:
                        cached_theme = next((x for x in CACHE.get("themes", [])
                                             if str(x.get("code")) == theme_code), None)
                        if cached_theme is not None:
                            cached_theme.update(summary)
                            for member in cached_theme.get("members", []):
                                item = returns.get(str(member.get("code")))
                                if item is not None:
                                    member.update({
                                        "change_pct": item.get("change_pct"),
                                        "return_status": item.get("status"),
                                        "previous_close": item.get("previous_close"),
                                        "previous_session": item.get("previous_session"),
                                    })
                    MEMBER_RETURN_STATE.update({
                        "running": False, "done": len(members), "total": len(members),
                        "success": success_count, "failed": len(members) - success_count,
                        "scope": cached_result.get("scope"),
                        "message": f"테마 구성 종목 등락률 완료 · 성공 {success_count}/{len(members)}",
                    })
                self.send_json({
                    "theme_code": theme_code,
                    "returns": returns,
                    "requested_count": len(members),
                    "success_count": success_count,
                    "summary": summary,
                    "source": "LS t8407 jnilclose (KRX previous close); Toss daily candles for legacy quotes only",
                })
            except Exception as exc:
                with LOCK:
                    MEMBER_RETURN_STATE.update({
                        "running": False, "message": f"테마 구성 종목 등락률 실패 · {theme_code}",
                    })
                print(f"[P2-MEMBER-RETURNS] theme={theme_code} error={exc}", flush=True)
                self.send_json({"error": str(exc)}, 502)
            return

        if route != "/api/recalculate":
            self.send_json({"error": "Not found"}, 404)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 4096:
                raise ValueError("요청 크기가 올바르지 않습니다.")
            payload = json.loads(self.rfile.read(length) or b"{}")
            scope = str(payload.get("scope", "")).upper()
            if scope not in {"T10", "T30", "T50", "ALL"}:
                raise ValueError("분석 범위는 T10/T30/T50/ALL 중 하나여야 합니다.")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.send_json({"error": str(exc)}, 400)
            return

        with LOCK:
            if STATE["running"] or MEMBER_RETURN_STATE.get("running") or ADMIN_STATE.get("running"):
                self.send_json({"error": "이미 분석 또는 관리 작업이 진행 중입니다."}, 409)
                return
            MEMBER_GENERATION += 1
            ANALYSIS_STARTED_MONOTONIC = time.perf_counter()
            MEMBER_RETURN_STATE.update({"running": False, "done": 0, "total": 0, "success": 0, "scope": scope, "message": "새 분석 결과 대기 중"})
            CACHE = None
            STATE.update({
                "running": True,
                "message": f"{scope} 토스 섹터 랭킹·선택 테마 구성종목 조회 시작",
                "error": None,
                "result": None,
                "scope": scope,
            })

        def worker():
            global CACHE
            started = time.perf_counter()
            print(f"[P2-TIMING] WORKER_START scope={scope}", flush=True)
            try:
                result = run_analysis(scope)
                with LOCK:
                    CACHE = result
                    generation = MEMBER_GENERATION
                    MEMBER_RETURN_STATE.update({
                        "running": True, "done": 0, "total": 0, "success": 0,
                        "scope": scope, "message": "구성 종목 등락률 자동 집계 대기 중",
                    })
                    STATE.update({
                        "running": False,
                        "message": (
                            f"{scope} 분석 완료 · 테마 {result['theme_count']}개 · "
                            f"현재가 {result['quote_success_count']}종목 수신 · "
                            f"실패 {result['quote_failure_count']}종목"
                        ),
                        "error": None,
                        "result": {
                            "theme_count": result["theme_count"],
                            "scope": scope,
                            "generated_at": result["generated_at"],
                            "quote_success_count": result["quote_success_count"],
                            "quote_failure_count": result["quote_failure_count"],
                        },
                    })
                print(
                    f"[P2-TIMING] WORKER_TOTAL={time.perf_counter()-started:.3f}s scope={scope}",
                    flush=True,
                )
                threading.Thread(
                    target=_background_member_returns,
                    args=(generation, scope),
                    name=f"p2-member-returns-{scope}",
                    daemon=True,
                ).start()
            except Exception as exc:
                print(
                    f"[P2-TIMING] WORKER_FAILED after={time.perf_counter()-started:.3f}s "
                    f"error={exc}",
                    flush=True,
                )
                with LOCK:
                    STATE.update({
                        "running": False,
                        "message": f"{scope} 분석 실패",
                        "error": str(exc),
                        "result": None,
                    })

        threading.Thread(target=worker, name=f"p2-{scope}", daemon=True).start()
        self.send_json({"ok": True, "message": f"{scope} 분석을 시작했습니다."}, 202)


if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 8766), Handler)
    except OSError as exc:
        print(f"[P2-SERVER] 포트 8766을 사용할 수 없습니다: {exc}", file=sys.stderr)
        print("이미 실행 중인 KR Theme Radar P2 창이 있는지 확인하세요.", file=sys.stderr)
        raise SystemExit(1)

    server.daemon_threads = True
    url = "http://127.0.0.1:8766"
    print(f"KR Theme Radar P2: {url}", flush=True)
    print("브라우저를 여는 중입니다...", flush=True)
    try:
        webbrowser.open(url)
    except Exception as exc:
        print(f"[P2-SERVER] 브라우저 자동 실행 실패: {exc}", flush=True)
        print(f"직접 브라우저에서 {url} 을 여세요.", flush=True)
    print("종료하려면 Ctrl+C", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[P2-SERVER] 종료 요청", flush=True)
    finally:
        server.server_close()
