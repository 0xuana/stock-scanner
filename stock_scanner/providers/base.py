"""Shared market-data provider contracts and schemas."""

from __future__ import annotations

import threading
import time
from datetime import date
from typing import Protocol

import polars as pl

DAILY_SCHEMA = {
    "symbol": pl.String,
    "date": pl.Date,
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Float64,
    "amount": pl.Float64,
}


class MarketDataProvider(Protocol):
    def stock_list(self) -> pl.DataFrame: ...

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame: ...

    def qfq_bars(self, symbol: str, raw: pl.DataFrame, start: date, end: date) -> pl.DataFrame: ...


class RateLimiter:
    """Thread-safe minimum interval limiter shared by concurrent calls."""

    def __init__(self, requests_per_second: float) -> None:
        self._interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self._last_call = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            delay = self._interval - (time.monotonic() - self._last_call)
            if delay > 0:
                time.sleep(delay)
            self._last_call = time.monotonic()
