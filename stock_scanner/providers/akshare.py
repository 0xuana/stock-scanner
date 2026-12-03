"""AkShare market-data provider."""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from datetime import date
from typing import Any, TypeVar

import polars as pl

from .base import DAILY_SCHEMA, RateLimiter
from .network import bypass_environment_proxies

LOG = logging.getLogger(__name__)
T = TypeVar("T")


class AkShareProvider:
    def __init__(self, *, timeout: float = 20.0, retries: int = 2, requests_per_second: float = 8.0, ak_module: Any | None = None) -> None:
        bypass_environment_proxies(("push2his.eastmoney.com",))
        if ak_module is None:
            import akshare as ak_module
        self.ak = ak_module
        self.timeout = timeout
        # Historical API name: retries is the total attempt count, not extra retries.
        self.retries = max(1, min(retries, 2))
        self.rate_limiter = RateLimiter(requests_per_second)

    def _retry(self, operation: Callable[[], T], description: str) -> T:
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self.rate_limiter.wait()
            try:
                return operation()
            except Exception as exc:
                last_error = exc
                if attempt < self.retries:
                    delay = min(0.5 * (2 ** (attempt - 1)), 6) + random.uniform(0, 0.3)
                    LOG.warning("%s failed (%s/%s): %s", description, attempt, self.retries, exc)
                    time.sleep(delay)
        assert last_error is not None
        raise RuntimeError(f"{description} failed after {self.retries} attempts: {type(last_error).__name__}: {last_error}") from last_error

    def stock_list(self) -> pl.DataFrame:
        pdf = self._retry(self.ak.stock_info_a_code_name, "fetch stock list")
        frame = pl.from_pandas(pdf, include_index=False).rename({"code": "symbol", "name": "name"})
        return frame.select(pl.col("symbol").cast(pl.String).str.zfill(6), pl.col("name").cast(pl.String)).unique("symbol", keep="last").sort("symbol")

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        return self._daily_bars(symbol, start, end, adjust="")

    def qfq_bars(self, symbol: str, raw: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
        from ..adjustment import align_qfq_cutoff
        return align_qfq_cutoff(self._daily_bars(symbol, start, end, adjust="qfq"), raw, end)

    def _daily_bars(self, symbol: str, start: date, end: date, *, adjust: str) -> pl.DataFrame:
        def fetch() -> Any:
            return self.ak.stock_zh_a_hist(symbol=symbol, period="daily", start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"), adjust=adjust, timeout=self.timeout)
        pdf = self._retry(fetch, f"fetch daily bars for {symbol}")
        if pdf.empty:
            return pl.DataFrame(schema=DAILY_SCHEMA)
        frame = pl.from_pandas(pdf, include_index=False).rename({"日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close", "成交量": "volume", "成交额": "amount"})
        required = [name for name in DAILY_SCHEMA if name != "symbol"]
        missing = set(required) - set(frame.columns)
        if missing:
            raise ValueError(f"AkShare response for {symbol} misses columns: {sorted(missing)}")
        return frame.select(pl.lit(symbol).alias("symbol"), pl.col("date").cast(pl.Date), *(pl.col(column).cast(pl.Float64, strict=False) for column in required[1:])).drop_nulls(["date", "close"]).sort("date")
