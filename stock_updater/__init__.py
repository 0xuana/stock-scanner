"""Market-data refresh service; no indicator calculation."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime
import logging
from pathlib import Path

import polars as pl

from stock_scanner.adjustment import ADJUSTMENTS
from stock_scanner.dates import default_end_date
from stock_scanner.cache import ParquetCache
from stock_scanner.providers import MarketDataProvider, build_provider
from stock_scanner.refresh_state import RefreshState, SHANGHAI

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class UpdateConfig:
    data_dir: Path = Path("data")
    results_dir: Path = Path("results")
    start: date = date(2018, 1, 1)
    end: date | None = None
    workers: int = 24
    timeout: float = 20
    retries: int = 2
    rate: float = 12
    data_source: str = "auto"
    include_st: bool = False
    limit: int | None = None
    latest_only: bool = True
    adjust: str = "qfq"


def update_data(config: UpdateConfig, provider: MarketDataProvider | None = None) -> pl.DataFrame:
    if config.adjust not in ADJUSTMENTS:
        raise ValueError("adjust must be qfq or none")
    if config.workers <= 0 or config.rate <= 0:
        raise ValueError("workers and rate must be positive")
    now = datetime.now(SHANGHAI)
    end = config.end or default_end_date(now)
    provider = provider or build_provider(config.data_source, timeout=config.timeout,
                                         retries=config.retries, requests_per_second=config.rate)
    if config.adjust == "qfq":
        configure = getattr(provider, "enable_parallel_factors", None)
        if configure is not None:
            configure(config.workers)
    stocks = provider.stock_list().select("symbol", "name")
    cache = ParquetCache(config.data_dir)
    adjusted_cache = ParquetCache(config.data_dir / "qfq") if config.adjust == "qfq" else None
    LOG.info("daily data is persisted as per-stock Parquet in the configured data directory")
    # Keep the complete universe so a later calculation can independently select ST stocks.
    metadata = config.data_dir / "stocks.parquet"
    temporary = metadata.with_suffix(".parquet.tmp")
    stocks.write_parquet(temporary)
    temporary.replace(metadata)
    if not config.include_st:
        stocks = stocks.filter(~pl.col("name").str.to_uppercase().str.contains(r"\*?ST"))
    if config.limit is not None:
        stocks = stocks.head(config.limit)
    state = RefreshState(config.data_dir / "data_refresh.parquet")
    failures: list[dict[str, str]] = []

    def update_one(stock: dict[str, object]) -> None:
        symbol = str(stock["symbol"])
        cached = cache.read(symbol)
        refresh = state.should_refresh(symbol, end, now)
        # Completed historical bars already in cache do not need another live request.
        if not cached.is_empty() and end < now.date() and cached.get_column("date").max() >= end:
            refresh = False
        initial_start = config.start
        if config.latest_only and not cached.is_empty():
            initial_start = max(initial_start, cached.get_column("date").min())
        daily = cache.update(provider, symbol, initial_start=initial_start, end=end, refresh=refresh)
        if daily.is_empty():
            raise ValueError("no daily bars available")
        if adjusted_cache is not None:
            adjusted = adjusted_cache.read(symbol)
            valid_basis = (not adjusted.is_empty() and "_price_adjustment" in adjusted.columns
                           and "_adjustment_end" in adjusted.columns
                           and adjusted.get_column("_price_adjustment").unique().to_list() == ["qfq"]
                           and adjusted.get_column("_adjustment_end").unique().to_list() == [end]
                           and adjusted.get_column("date").min() <= daily.get_column("date").min()
                           and adjusted_cache.path_for(symbol).stat().st_mtime_ns >= cache.path_for(symbol).stat().st_mtime_ns)
            if refresh or not valid_basis:
                # Rebuild the whole adjusted history: dividends can change all older prices.
                adjusted = provider.qfq_bars(symbol, daily, daily.get_column("date").min(), end)
                if adjusted.is_empty():
                    raise ValueError("no forward-adjusted daily bars available")
                adjusted_cache.write(symbol, adjusted.with_columns(
                    pl.lit("qfq").alias("_price_adjustment"),
                    pl.lit(end).cast(pl.Date).alias("_adjustment_end"),
                ))
        if refresh:
            latest_available = daily.get_column("date").max()
            state.mark_checked(symbol, end, now, available_end=latest_available)
            if latest_available < end:
                LOG.info("symbol=%s cached through %s; requested=%s; recheck after 15 minutes", symbol, latest_available, end)

    executor = ThreadPoolExecutor(max_workers=config.workers)
    futures = {}
    try:
        futures = {executor.submit(update_one, row): str(row["symbol"]) for row in stocks.to_dicts()}
        for count, future in enumerate(as_completed(futures), 1):
            symbol = futures[future]
            try:
                future.result()
            except Exception as exc:
                LOG.error("update failed for %s: %s", symbol, exc)
                failures.append({"symbol": symbol, "error_type": type(exc).__name__, "error": str(exc)})
            if count % 100 == 0 or count == len(futures):
                LOG.info("updated %s/%s; failures=%s", count, len(futures), len(failures))
    except BaseException:
        for future in futures:
            future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)
        close = getattr(provider, "close", None)
        if close is not None:
            close()
    finally:
        state.write()
    result = pl.DataFrame(failures, schema={"symbol": pl.String, "error_type": pl.String, "error": pl.String}).sort("symbol")
    config.results_dir.mkdir(parents=True, exist_ok=True)
    result.write_csv(config.results_dir / "update_failures.csv")
    return result
