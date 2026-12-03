"""Offline MACD calculation service, using only cached daily bars."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import logging
from pathlib import Path

import polars as pl

from stock_scanner.adjustment import ADJUSTMENTS
from stock_scanner.dates import default_end_date
from stock_scanner.cache import ParquetCache
from stock_scanner.cross_conditions import CycleCondition, evaluate_cycle, validate_conditions
from stock_scanner.indicators import macd
from stock_scanner.timeframe import to_monthly, to_weekly
from .reports import describe_conditions, export_reports
from .price_context import PRICE_SCHEMA, price_context

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class CalculationConfig:
    conditions: tuple[CycleCondition, ...]
    data_dir: Path = Path("data")
    results_dir: Path = Path("results")
    start: date | None = None
    end: date | None = None
    include_st: bool = False
    limit: int | None = None
    convergence_steps: int = 3
    upcoming_horizon: float = 2
    exclude_symbols: tuple[str, ...] = ()
    adjust: str = "qfq"


def calculate(config: CalculationConfig) -> tuple[pl.DataFrame, pl.DataFrame]:
    validate_conditions(config.conditions)
    end = config.end or default_end_date()
    if config.adjust not in ADJUSTMENTS:
        raise ValueError("adjust must be qfq or none")
    cache = ParquetCache(config.data_dir / "qfq" if config.adjust == "qfq" else config.data_dir)
    metadata = config.data_dir / "stocks.parquet"
    if not metadata.exists():
        raise ValueError("stock metadata missing; run the update command first")
    stocks = pl.read_parquet(metadata).sort("symbol")
    if not config.include_st:
        stocks = stocks.filter(~pl.col("name").str.to_uppercase().str.contains(r"\*?ST"))
    if config.limit is not None:
        stocks = stocks.head(config.limit)
    if config.exclude_symbols:
        stocks = stocks.filter(~pl.col("symbol").is_in(config.exclude_symbols))
    schema = {"symbol": pl.String, "name": pl.String, **PRICE_SCHEMA}
    for condition in config.conditions:
        schema.update({f"{condition.cycle}_golden_cross_date": pl.String,
                       f"{condition.cycle}_golden_cross_bars_ago": pl.Int64,
                       f"{condition.cycle}_status": pl.String})
    rows, selected, failures = [], [], []
    for stock in stocks.to_dicts():
        symbol = str(stock["symbol"])
        try:
            daily = cache.read(symbol)
            if config.adjust == "qfq":
                if (daily.is_empty() or "_price_adjustment" not in daily.columns
                    or "_adjustment_end" not in daily.columns
                    or daily.get_column("_price_adjustment").unique().to_list() != ["qfq"]
                    or daily.get_column("_adjustment_end").unique().to_list() != [end]):
                    raise ValueError("matching forward-adjusted cache missing; run update with --adjust qfq for this cutoff first")
                raw_path = config.data_dir / f"{symbol}.parquet"
                if raw_path.exists() and raw_path.stat().st_mtime_ns > cache.path_for(symbol).stat().st_mtime_ns:
                    raise ValueError("raw history changed after forward adjustment; run update with --adjust qfq first")
            if config.start is not None:
                daily = daily.filter(pl.col("date") >= config.start)
            daily = daily.filter(pl.col("date") <= end)
            if daily.is_empty():
                raise ValueError("no cached daily bars in requested interval; run update first")
            row = {"symbol": symbol, "name": str(stock["name"]), **price_context(daily)}
            matches = []
            for condition in config.conditions:
                bars = {"daily": lambda x: x, "weekly": to_weekly, "monthly": to_monthly}[condition.cycle](daily)
                passed, columns = evaluate_cycle(macd(bars), condition, config.convergence_steps, config.upcoming_horizon)
                row.update(columns)
                matches.append(passed)
            rows.append(row)
            if all(matches):
                selected.append(row)
        except Exception as exc:
            LOG.error("calculation failed for %s: %s", symbol, exc)
            failures.append({"symbol": symbol, "error_type": type(exc).__name__, "error": str(exc)})
    all_results = pl.DataFrame(rows, schema=schema).sort("symbol")
    matched = pl.DataFrame(selected, schema=schema).sort("symbol")
    failed = pl.DataFrame(failures, schema={"symbol": pl.String, "error_type": pl.String, "error": pl.String}).sort("symbol")
    description = describe_conditions(config.conditions, config.convergence_steps, config.upcoming_horizon)
    report_path = export_reports(all_results, matched, failed, config.results_dir, description,
                                 config.conditions, data_end=end, adjust=config.adjust)
    LOG.info("report written: %s", report_path.name)
    LOG.info("calculated=%s matched=%s failures=%s", all_results.height, matched.height, failed.height)
    return matched, failed
