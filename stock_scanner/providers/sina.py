"""Single-attempt Sina daily data, independent from other sources."""
from __future__ import annotations
from datetime import date
import threading
import polars as pl
import requests
from .base import DAILY_SCHEMA, RateLimiter


class SinaProvider:
    def __init__(self, *, timeout: float = 20, requests_per_second: float = 1) -> None:
        self.timeout = timeout
        self._rate = RateLimiter(min(requests_per_second, 1))
        self._local = threading.local()

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        # Reuse AKShare's published decoder, without its unnecessary share-capital request.
        from akshare.stock.stock_zh_a_sina import hk_js_decode, zh_sina_a_stock_hist_url
        from py_mini_racer import py_mini_racer
        self._rate.wait()
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.trust_env = False
            self._local.session = session
        response = session.get(zh_sina_a_stock_hist_url.format(("bj" if symbol.startswith(("4", "8", "92")) else "sh" if symbol.startswith("6") else "sz") + symbol), timeout=self.timeout)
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

    def qfq_bars(self, symbol: str, raw: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
        import json
        from akshare.stock.stock_zh_a_sina import zh_sina_a_stock_qfq_url
        from ..adjustment import apply_qfq
        self._rate.wait()
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.trust_env = False
            self._local.session = session
        prefix = "bj" if symbol.startswith(("4", "8", "92")) else "sh" if symbol.startswith("6") else "sz"
        response = session.get(zh_sina_a_stock_qfq_url.format(prefix + symbol), timeout=self.timeout)
        response.raise_for_status()
        payload, _ = json.JSONDecoder().raw_decode(response.text.split("=", 1)[1].lstrip())
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ValueError("Sina adjustment factor list is missing")
        if rows:
            factors = pl.DataFrame(rows).select(
                pl.col("d").str.to_date().alias("date"),
                (1 / pl.col("f").cast(pl.Float64)).alias("factor"),
            ).unique("date", keep="last")
        else:
            factors = pl.DataFrame({"date": [date(1900, 1, 1)], "factor": [1.0]})
        return apply_qfq(raw, factors, end).filter(pl.col("date") >= start)
