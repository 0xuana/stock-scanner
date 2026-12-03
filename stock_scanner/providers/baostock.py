"""Single-attempt BaoStock daily data for Shanghai and Shenzhen."""
from __future__ import annotations

from datetime import date
import logging
import threading

import polars as pl

from .base import DAILY_SCHEMA, RateLimiter

LOG = logging.getLogger(__name__)


class BaoStockProvider:
    def __init__(self, *, timeout: float = 20, retries: int = 2,
                 requests_per_second: float = 8) -> None:
        import baostock as bs
        self.bs = bs
        self.timeout = timeout
        self.attempts = max(1, min(retries, 2))
        self._lock = threading.Lock()
        self._connected = False
        self._rate = RateLimiter(requests_per_second)

    def stock_list(self) -> pl.DataFrame:
        from .akshare import AkShareProvider
        return AkShareProvider(timeout=self.timeout, retries=self.attempts).stock_list()

    def _bao_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        # BaoStock uses a process-global socket. Keep login/query/pagination together.
        with self._lock:
            if not self._connected:
                result = self.bs.login()
                if result.error_code != "0":
                    raise RuntimeError(f"BaoStock login: {result.error_code} {result.error_msg}")
                import baostock.common.context as context
                context.default_socket.settimeout(self.timeout)
                self._connected = True
            self._rate.wait()
            code = ("sh." if symbol.startswith("6") else "sz.") + symbol
            result = self.bs.query_history_k_data_plus(
                code, "date,code,open,high,low,close,volume,amount",
                start_date=start.isoformat(), end_date=end.isoformat(),
                frequency="d", adjustflag="3",
            )
            if result.error_code != "0":
                raise RuntimeError(f"BaoStock query: {result.error_code} {result.error_msg}")
            rows = []
            while result.next():
                rows.append(result.get_row_data())
            if result.error_code != "0":
                raise RuntimeError(f"BaoStock pagination: {result.error_code} {result.error_msg}")
        if not rows:
            return pl.DataFrame(schema=DAILY_SCHEMA)
        frame = pl.DataFrame(rows, schema=result.fields, orient="row")
        return frame.select(
            pl.lit(symbol).alias("symbol"), pl.col("date").str.to_date(),
            *(pl.col(key).cast(pl.Float64, strict=False) for key in ("open", "high", "low", "close")),
            (pl.col("volume").cast(pl.Float64, strict=False) / 100).alias("volume"),
            pl.col("amount").cast(pl.Float64, strict=False),
        ).drop_nulls(["date", "close"]).sort("date")

    def supports(self, symbol: str) -> bool:
        return not symbol.startswith(("4", "8", "92"))

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        if not self.supports(symbol):
            raise ValueError("BaoStock does not support Beijing stocks")
        try:
            return self._bao_bars(symbol, start, end)
        except Exception:
            with self._lock:
                self._connected = False
            raise

    def close(self) -> None:
        """Release the process-global BaoStock socket after the update completes."""
        with self._lock:
            if self._connected:
                import baostock.common.context as context
                try:
                    self.bs.logout()
                finally:
                    context.default_socket.close()
                    self._connected = False
