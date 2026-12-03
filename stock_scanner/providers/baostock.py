"""BaoStock daily bars, with Sina for the unsupported Beijing market."""
from __future__ import annotations

from datetime import date
import logging
import threading

import polars as pl
import requests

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
        self._sina_rate = RateLimiter(1)
        self._local = threading.local()

    def stock_list(self) -> pl.DataFrame:
        from .akshare import AkShareProvider
        return AkShareProvider(timeout=self.timeout, retries=self.attempts).stock_list()

    def _sina_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        # Reuse AKShare's published decoder, without its unnecessary share-capital request.
        from akshare.stock.stock_zh_a_sina import hk_js_decode, zh_sina_a_stock_hist_url
        from py_mini_racer import py_mini_racer
        self._sina_rate.wait()
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.trust_env = False
            self._local.session = session
        response = session.get(zh_sina_a_stock_hist_url.format("bj" + symbol), timeout=self.timeout)
        response.raise_for_status()
        encoded = response.text.split("=", 1)[1].split(";", 1)[0].replace('"', '')
        decoder = py_mini_racer.MiniRacer()
        decoder.eval(hk_js_decode)
        rows = decoder.call("d", encoded)
        if not rows:
            return pl.DataFrame(schema=DAILY_SCHEMA)
        frame = pl.DataFrame(rows)
        return frame.select(
            pl.lit(symbol).alias("symbol"),
            pl.col("date").cast(pl.String).str.slice(0, 10).str.to_date(),
            *(pl.col(key).cast(pl.Float64) for key in ("open", "high", "low", "close")),
            (pl.col("volume").cast(pl.Float64) / 100).alias("volume"),
            pl.col("amount").cast(pl.Float64),
        ).filter(pl.col("date").is_between(start, end)).sort("date")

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

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        for attempt in range(self.attempts):
            try:
                if symbol.startswith(("4", "8", "92")):
                    return self._sina_bars(symbol, start, end)
                return self._bao_bars(symbol, start, end)
            except Exception:
                with self._lock:
                    self._connected = False
                if attempt + 1 == self.attempts:
                    raise
                LOG.warning("daily data failed for %s; retrying once", symbol)
        raise AssertionError("unreachable")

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
