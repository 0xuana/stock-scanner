"""CLI routing for independent refresh and calculation services."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import logging
import math
import os
from pathlib import Path

from dotenv import load_dotenv

from .adjustment import ADJUSTMENTS
from .dates import default_end_date
from .cross_conditions import CycleCondition, validate_conditions
from .refresh_state import SHANGHAI
from .shutdown import InterruptController


def parse_args(mode: str = "all", argv: list[str] | None = None) -> argparse.Namespace:
    load_dotenv(".env")
    parser = argparse.ArgumentParser(description=f"Stock scanner: {mode}")
    parser.add_argument("--data-dir", type=Path, default=Path(os.getenv("DATA_STORAGE_DIR") or "data"))
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    parser.add_argument("--start", type=date.fromisoformat, default=date(2018, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=default_end_date(), help="inclusive cutoff date; defaults to yesterday in Asia/Shanghai")
    parser.add_argument("--adjust", choices=ADJUSTMENTS, default="qfq", help="price basis: qfq=forward adjusted (default), none=unadjusted; MACD stays (10,20,8)")
    parser.add_argument("--include-st", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--log-file", type=Path, default=Path(f"logs/{mode}.log"))
    if mode != "calculate":
        parser.add_argument("--latest-only", action="store_true", default=True, help="update existing caches forward without backfilling before their first bar")
        parser.add_argument("--backfill-history", action="store_false", dest="latest_only", help="also fetch missing history before the first cached bar")
        parser.add_argument("--workers", type=int, default=24)
        parser.add_argument("--timeout", type=float, default=20)
        parser.add_argument("--rate", type=float, default=12)
        parser.add_argument("--data-source", choices=("auto", "tencent", "akshare", "baostock", "sina"), default="auto")
    if mode != "update":
        for cycle in ("daily", "weekly", "monthly"):
            parser.add_argument(f"--{cycle}", action="store_true", help="show cycle columns without filtering")
            parser.add_argument(f"--{cycle}-bars", nargs=2, type=int, metavar=("MIN", "MAX"), help="inclusive cross age in bars; current bar = 0")
            parser.add_argument(f"--{cycle}-dates", nargs=2, type=date.fromisoformat, metavar=("START", "END"), help="inclusive cross dates (YYYY-MM-DD)")
            parser.add_argument(f"--{cycle}-upcoming", action="store_true", help="include approaching crosses (OR with cross window)")
            parser.add_argument(f"--{cycle}-bullish", action="store_true", help="also require current DIF >= DEA")
        parser.add_argument("--convergence-steps", type=int, default=3)
        parser.add_argument("--upcoming-horizon", type=float, default=2)
    args = parser.parse_args(argv)
    try:
        if args.start > args.end:
            raise ValueError("--start must be on or before --end")
        if args.limit is not None and args.limit <= 0:
            raise ValueError("--limit must be positive")
        if mode != "calculate":
            if args.workers <= 0 or any(not math.isfinite(v) or v <= 0 for v in (args.rate, args.timeout)):
                raise ValueError("workers, rate and timeout must be positive")
        if mode != "update":
            if args.convergence_steps < 1 or not math.isfinite(args.upcoming_horizon) or args.upcoming_horizon <= 0:
                raise ValueError("convergence steps and upcoming horizon must be positive and finite")
            conditions = []
            for cycle in ("daily", "weekly", "monthly"):
                bars, dates = getattr(args, f"{cycle}_bars"), getattr(args, f"{cycle}_dates")
                upcoming, bullish = getattr(args, f"{cycle}_upcoming"), getattr(args, f"{cycle}_bullish")
                if getattr(args, cycle) or bars is not None or dates is not None or upcoming or bullish:
                    conditions.append(CycleCondition(cycle, tuple(bars) if bars is not None else None,
                                                     tuple(dates) if dates is not None else None, upcoming, bullish))
            args.conditions = tuple(conditions)
            validate_conditions(args.conditions)
    except ValueError as exc:
        parser.error(str(exc))
    return args


def main(mode: str = "all") -> None:
    # Validate everything before updating data, including combined-run filter options.
    args = parse_args(mode)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(args.log_file, encoding="utf-8")], force=True)
    interrupts = InterruptController()
    interrupts.install()
    skipped_symbols: tuple[str, ...] = ()
    try:
        if mode != "calculate":
            from stock_updater import UpdateConfig, update_data
            failed = update_data(UpdateConfig(data_dir=args.data_dir, results_dir=args.results_dir,
                start=args.start, end=args.end, workers=args.workers, timeout=args.timeout,
                rate=args.rate, data_source=args.data_source,
                include_st=args.include_st, limit=args.limit, latest_only=args.latest_only, adjust=args.adjust))
            if failed.height:
                skipped_symbols = tuple(failed.get_column("symbol").to_list())
                logging.warning("update finished with %s failures; skipping failed updates; inspect update_failures.csv", failed.height)
                if mode == "update":
                    raise SystemExit(1)
        if mode != "update":
            from stock_calculator import CalculationConfig, calculate
            _, failed = calculate(CalculationConfig(conditions=args.conditions, data_dir=args.data_dir,
                results_dir=args.results_dir, start=args.start, end=args.end,
                include_st=args.include_st, limit=args.limit, convergence_steps=args.convergence_steps,
                upcoming_horizon=args.upcoming_horizon, exclude_symbols=skipped_symbols, adjust=args.adjust))
            if failed.height:
                raise SystemExit(1)
    except KeyboardInterrupt:
        logging.warning("operation interrupted")
        raise SystemExit(130) from None
    except (ValueError, OSError) as exc:
        logging.error("operation failed: %s", exc)
        raise SystemExit(1) from None


def update_main() -> None:
    main("update")


def calculate_main() -> None:
    main("calculate")
