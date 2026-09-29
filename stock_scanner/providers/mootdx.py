"""mootdx daily K-line provider."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import date
from typing import Any

import polars as pl

from .base import DAILY_SCHEMA, MarketDataProvider, RateLimiter

LOG = logging.getLogger(__name__)


class MootdxProvider:
    PAGE_SIZE = 800

    def __init__(self, *, timeout: float = 20.0, requests_per_second: float = 12.0, fallback: MarketDataProvider | None = None, client_factory: Callable[[], Any] | None = None) -> None:
        self.timeout = timeout
        self.fallback = fallback
        self.rate_limiter = RateLimiter(requests_per_second)
        self._client_factory = client_factory
        self._local = threading.local()

    def stock_list(self) -> pl.DataFrame:
        if self.fallback is None:
            raise RuntimeError("mootdx provider requires a stock-list provider")
        return self.fallback.stock_list()

    def _client(self) -> Any:
        client = getattr(self._local, "client", None)
        if client is None:
            if self._client_factory is None:
                from mootdx.quotes import Quotes
                client = Quotes.factory(market="std", timeout=int(self.timeout))
            else:
                client = self._client_factory()
            self._local.client = client
        return client

    @staticmethod
    def _convert(symbol: str, pdf: Any) -> pl.DataFrame:
        if pdf is None or pdf.empty:
            return pl.DataFrame(schema=DAILY_SCHEMA)
        frame = pl.from_pandas(pdf.reset_index(), include_index=False)
        frame = frame.rename({source: target for source, target in {"datetime": "date", "vol": "volume"}.items() if source in frame.columns})
        if "amount" not in frame.columns:
            frame = frame.with_columns(pl.lit(None, dtype=pl.Float64).alias("amount"))
        required = {"date", "open", "high", "low", "close", "volume", "amount"}
        missing = required - set(frame.columns)
        if missing:
            raise ValueError(f"mootdx response misses columns: {sorted(missing)}")
        return frame.select(pl.lit(symbol).alias("symbol"), pl.col("date").cast(pl.Datetime).dt.date(), *(pl.col(column).cast(pl.Float64, strict=False) for column in ("open", "high", "low", "close", "volume", "amount"))).drop_nulls(["date", "close"]).unique(["symbol", "date"], keep="last").sort("date")

    def _mootdx_daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        pages: list[pl.DataFrame] = []
        offset = 0
        while True:
            self.rate_limiter.wait()
            pdf = self._client().bars(symbol=symbol, frequency="day", start=offset, offset=self.PAGE_SIZE)
            page = self._convert(symbol, pdf)
            if page.is_empty():
                break
            pages.append(page)
            if page.get_column("date").min() <= start or page.height < self.PAGE_SIZE:
                break
            offset += self.PAGE_SIZE
        if not pages:
            return pl.DataFrame(schema=DAILY_SCHEMA)
        return pl.concat(pages, how="vertical_relaxed").filter(pl.col("date").is_between(start, end, closed="both")).unique(["symbol", "date"], keep="last").sort("date")

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        try:
            return self._mootdx_daily_bars(symbol, start, end)
        except Exception as exc:
            if self.fallback is None:
                raise
            LOG.warning("mootdx failed for %s, falling back: %s", symbol, exc)
            return self.fallback.daily_bars(symbol, start, end)
