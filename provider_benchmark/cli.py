from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Sequence

from .cache import CacheReplayProvider, CacheWritingProvider, QuoteCache
from .providers import load_live_adapters
from .runner import run_suite, write_results
from .universe import SUPPORTED_SCOPES, Universe, load_universe, write_universe
from .session import validate_session_label

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "data" / "processed" / "provider_benchmarks"
DEFAULT_CACHE = ROOT / "data" / "cache" / "provider_benchmark"


def _scopes(value: str) -> tuple[int, ...]:
    parsed: list[int] = []
    for raw in value.split(","):
        try:
            scope = int(raw.strip())
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"잘못된 범위: {raw}") from exc
        if scope not in SUPPORTED_SCOPES:
            raise argparse.ArgumentTypeError(f"범위는 {SUPPORTED_SCOPES} 중에서 선택하세요.")
        if scope in parsed:
            raise argparse.ArgumentTypeError(f"범위가 중복되었습니다: T{scope}")
        parsed.append(scope)
    if not parsed:
        raise argparse.ArgumentTypeError("범위를 하나 이상 입력하세요.")
    return tuple(parsed)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="provider_benchmark",
        description="Toss REST와 Kiwoom 0B WebSocket을 같은 종목 목록으로 비교합니다.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-universe", help="P2 CSV에서 고정된 공통 종목 목록 JSON 생성")
    create.add_argument("--input-csv", required=True, help="P2 Toss 시세 CSV 경로")
    create.add_argument("--output", required=True, help="생성할 universe JSON 경로")
    create.add_argument("--universe-id", default="", help="선택할 목록 식별자")

    run = commands.add_parser("run", help="T10/T30/T50/T100 범위 측정")
    run.add_argument("--universe", required=True, help="공통 종목 목록 JSON")
    run.add_argument("--session", choices=("intraday", "after_hours"), required=True,
                     help="장중/장 종료 후 측정 구간. 결과는 별도 파일로 저장")
    run.add_argument("--scopes", type=_scopes, default=SUPPORTED_SCOPES,
                     help="쉼표로 구분한 범위 (기본: 10,30,50,100)")
    run.add_argument("--duration", type=float, default=20.0,
                     help="Kiwoom 등록 승인 후 측정 초 (기본: 20)")
    run.add_argument("--rounds", type=int, default=2,
                     help="공급자 시작 순서를 교대할 회차 수 (기본: 2)")
    run.add_argument("--poll-interval", type=float, default=2.0,
                     help="Toss REST 반복 조회 간격 초. 기존 공유 제한기도 적용됨")
    run.add_argument("--mode", choices=("cache", "live"), default="cache",
                     help="기본 cache는 네트워크를 쓰지 않습니다. live는 실제 API를 호출합니다.")
    run.add_argument("--output-dir", default=str(DEFAULT_OUTPUT), help="JSON/CSV 결과 위치")
    run.add_argument("--cache-dir", default=str(DEFAULT_CACHE), help="벤치마크 전용 가격 캐시 위치")
    run.add_argument("--cache-ttl-seconds", type=float, default=300.0,
                     help="캐시 재생 최대 나이 초 (기본: 300)")
    run.add_argument("--max-reconnects", type=int, default=2,
                     help="Kiwoom 연결 중단 후 추가 연결 시도 횟수")
    run.add_argument("--confirm-live-api", action="store_true",
                     help="실 API 호출과 공유 Toss 제한기 사용을 확인합니다")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "create-universe":
        universe = Universe.from_csv(args.input_csv, universe_id=args.universe_id)
        target = write_universe(universe, args.output)
        print(f"universe={target} symbols={len(universe.symbols)} sha256={universe.symbols_sha256}")
        return 0

    if args.duration < 0 or args.poll_interval <= 0:
        parser.error("--duration은 0 이상, --poll-interval은 0보다 커야 합니다.")
    if args.rounds < 1 or args.rounds > 20:
        parser.error("--rounds는 1~20 사이여야 합니다.")
    if args.cache_ttl_seconds <= 0:
        parser.error("--cache-ttl-seconds는 0보다 커야 합니다.")
    if args.max_reconnects < 0 or args.max_reconnects > 10:
        parser.error("--max-reconnects는 0~10 사이여야 합니다.")
    if args.mode == "live" and not args.confirm_live_api:
        parser.error("live 모드는 --confirm-live-api가 있어야 실행할 수 있습니다.")
    try:
        session_validation = validate_session_label(args.session)
    except ValueError as exc:
        parser.error(str(exc))
    universe = load_universe(args.universe)
    try:
        for count in args.scopes:
            universe.select(count)
    except ValueError as exc:
        parser.error(str(exc))

    cache = QuoteCache(args.cache_dir, ttl_seconds=args.cache_ttl_seconds)
    if args.mode == "cache":
        providers = [
            CacheReplayProvider(cache, "toss_rest"),
            CacheReplayProvider(cache, "kiwoom_ws_0b"),
        ]
    else:
        # External authentication and network clients are created only behind --mode live.
        try:
            toss, kiwoom = load_live_adapters(ROOT, max_reconnects=args.max_reconnects)
        except Exception as exc:
            print(f"실행 준비 실패: {type(exc).__name__}. 인증값이나 예외 응답은 출력하지 않았습니다.")
            return 2
        providers = [CacheWritingProvider(toss, cache), CacheWritingProvider(kiwoom, cache)]

    try:
        payload = asyncio.run(run_suite(
            universe, providers, scopes=args.scopes, session_type=args.session,
            duration_seconds=args.duration,
            poll_interval_seconds=args.poll_interval,
            rounds=args.rounds,
            session_validation=session_validation,
        ))
        if args.mode == "cache":
            payload["run_mode"] = "cache_replay"
        else:
            payload["run_mode"] = "live"
        paths = write_results(payload, args.output_dir)
    except Exception as exc:
        print(f"벤치마크 실패: {type(exc).__name__}. 예외 본문은 자격정보 보호를 위해 출력하지 않았습니다.")
        return 1

    for item in payload["results"]:
        prefix = f"{item['provider']} {item.get('round_id', '')} {item['scope']} {item['session_type']}"
        if item.get("run_mode") == "cache_replay":
            print(
                f"{prefix} 캐시 hit={item.get('cache_hit_count', 0)} "
                f"miss={item.get('cache_miss_count', 0)} "
                f"expired={item.get('cache_expired_symbol_count', 0)} "
                f"read={item.get('cache_read_ms')}ms"
            )
        elif item.get("provider_metric_type") == "rest_price_snapshot":
            print(
                f"{prefix} 스냅샷={item.get('snapshot_count')}/"
                f"{item.get('requested_symbol_count')} "
                f"첫스냅샷={item.get('first_snapshot_ms')}ms "
                f"관찰시간={item.get('collection_elapsed_ms')}ms "
                f"요청시도={item.get('request_attempt_count')} "
                f"재시도={item.get('retry_count')} "
                f"네트워크재시도={item.get('network_retry_count')} "
                f"429={item.get('rate_limit_count', 0)} "
                f"상태={item.get('final_error_status') or item.get('collection_status')}"
            )
        else:
            print(
                f"{prefix} 그룹ACK={item.get('registration_group_accepted_count')}/"
                f"{item.get('registration_group_requested_count')} "
                f"개별승인=미확인 체결종목={item.get('trade_event_received_symbol_count')}/"
                f"{item.get('requested_symbol_count')} 유효가격종목={item.get('valid_trade_price_symbol_count')} "
                f"이벤트={item.get('trade_event_count')} "
                f"첫체결={item.get('first_trade_event_ms')}ms "
                f"관찰시간={item.get('collection_elapsed_ms')}ms "
                f"429={item.get('rate_limit_count', 0)}"
            )
    print(f"JSON={paths['json']}")
    print(f"SUMMARY_CSV={paths['summary_csv']}")
    print(f"SYMBOLS_CSV={paths['symbols_csv']}")
    if args.mode == "cache":
        print("cache replay 결과입니다. 실 API 측정값으로 해석하지 마세요.")
    return 0
