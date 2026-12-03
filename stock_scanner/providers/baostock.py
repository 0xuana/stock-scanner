"""Single-attempt BaoStock daily data for Shanghai and Shenzhen."""
from __future__ import annotations

from datetime import date
import logging
import threading
from concurrent.futures import ProcessPoolExecutor
import multiprocessing

import polars as pl

from .base import DAILY_SCHEMA, RateLimiter

LOG = logging.getLogger(__name__)
_WORKER_TIMEOUT: float | None = None
_WORKER_CONNECTED = False


def _query_factor_rows(code: str, end: str):
    import baostock as bs
    global _WORKER_CONNECTED
    if _WORKER_TIMEOUT is not None and not _WORKER_CONNECTED:
        import contextlib
        import io
        import baostock.common.context as context
        with contextlib.redirect_stdout(io.StringIO()):
            login = bs.login()
        if login.error_code != "0":
            context.default_socket.close()
            raise RuntimeError(f"BaoStock factor login: {login.error_code} {login.error_msg}")
        context.default_socket.settimeout(_WORKER_TIMEOUT)
        _WORKER_CONNECTED = True
    result = bs.query_adjust_factor(code, start_date="1990-01-01", end_date=end)
    rows = []
    while result.error_code == "0" and result.next():
        rows.append(result.get_row_data())
    if result.error_code != "0":
        if _WORKER_TIMEOUT is not None:
            _WORKER_CONNECTED = False
            import baostock.common.context as context
            context.default_socket.close()
        raise RuntimeError(f"BaoStock adjustment: {result.error_code} {result.error_msg}")
    return rows, result.fields


def _close_factor_connection() -> None:
    import contextlib
    import io
    import baostock as bs
    import baostock.common.context as context
    if not hasattr(context, "default_socket"):
        return
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            if _WORKER_CONNECTED:
                bs.logout()
        finally:
            context.default_socket.close()


def _open_factor_connection(timeout: float) -> None:
    # Do not perform network login in an initializer: failure would break the whole pool.
    import socket
    from multiprocessing.util import Finalize
    global _WORKER_TIMEOUT
    _WORKER_TIMEOUT = timeout
    socket.setdefaulttimeout(timeout)
    Finalize(None, _close_factor_connection, exitpriority=10)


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
        self._factor_workers = 1
        self._factor_pool: ProcessPoolExecutor | None = None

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

    def qfq_bars(self, symbol: str, raw: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
        from ..adjustment import apply_qfq
        if not self.supports(symbol):
            raise ValueError("BaoStock does not support Beijing stocks")
        code = ("sh." if symbol.startswith("6") else "sz.") + symbol
        if self._factor_workers > 1:
            with self._lock:
                if self._factor_pool is None:
                    self._factor_pool = ProcessPoolExecutor(
                        max_workers=self._factor_workers,
                        mp_context=multiprocessing.get_context("spawn"),
                        initializer=_open_factor_connection,
                        initargs=(self.timeout,),
                    )
                pool = self._factor_pool
            self._rate.wait()
            rows, fields = pool.submit(_query_factor_rows, code, end.isoformat()).result()
        else:
            with self._lock:
                if not self._connected:
                    result = self.bs.login()
                    if result.error_code != "0":
                        raise RuntimeError(f"BaoStock login: {result.error_code} {result.error_msg}")
                    import baostock.common.context as context
                    context.default_socket.settimeout(self.timeout)
                    self._connected = True
                self._rate.wait()
                rows, fields = _query_factor_rows(code, end.isoformat())
        # Cumulative backward factors start at one before the first corporate action.
        factors = pl.DataFrame({"date": [date(1900, 1, 1)], "factor": [1.0]})
        if rows:
            events = pl.DataFrame(rows, schema=fields, orient="row").select(
                pl.col("dividOperateDate").str.to_date().alias("date"),
                pl.col("backAdjustFactor").cast(pl.Float64).alias("factor"),
            )
            factors = pl.concat([factors, events]).unique("date", keep="last").sort("date")
        return apply_qfq(raw, factors, end).filter(pl.col("date") >= start)

    def enable_parallel_factors(self, workers: int) -> None:
        self._factor_workers = max(1, min(workers, 4))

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
        if self._factor_pool is not None:
            self._factor_pool.shutdown(wait=True)
            self._factor_pool = None
        with self._lock:
            if self._connected:
                import baostock.common.context as context
                try:
                    self.bs.logout()
                finally:
                    context.default_socket.close()
                    self._connected = False
