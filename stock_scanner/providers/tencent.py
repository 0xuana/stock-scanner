"""Tencent daily K-line provider."""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta
from typing import Any

import polars as pl
import requests

from .base import DAILY_SCHEMA, MarketDataProvider, RateLimiter

LOG = logging.getLogger(__name__)


class TencentProvider:
    HOSTS = ("https://web.ifzq.gtimg.cn", "https://proxy.finance.qq.com/ifzqgtimg", "https://ifzq.gtimg.cn")
    PATH = "/appstock/app/fqkline/get"
    USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

    def __init__(self, *, timeout: float = 20.0, retries: int = 2, requests_per_second: float = 8.0, fallback: MarketDataProvider | None = None) -> None:
        self.timeout = timeout
        self.retries = max(1, min(retries, 2))
        self.rate_limiter = RateLimiter(requests_per_second)
        self.fallback = fallback
        self._host_lock = threading.Lock()
        self._host_cursor = 0
        self._down_until: dict[str, float] = {}
        self._local = threading.local()

    def stock_list(self) -> pl.DataFrame:
        if self.fallback is None:
            raise RuntimeError("Tencent does not provide the scanner stock universe")
        return self.fallback.stock_list()

    @staticmethod
    def _market_prefix(symbol: str) -> str:
        if symbol.startswith(("4", "8", "92")):
            return "bj"
        return "sh" if symbol.startswith(("5", "6", "9")) else "sz"

    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.trust_env = False
            session.headers.update({"User-Agent": self.USER_AGENT, "Referer": "https://gu.qq.com/"})
            self._local.session = session
        return session

    def _available_hosts(self) -> list[str]:
        now = time.monotonic()
        with self._host_lock:
            start = self._host_cursor
            self._host_cursor = (self._host_cursor + 1) % len(self.HOSTS)
            ordered = list(self.HOSTS[start:] + self.HOSTS[:start])
            available = [host for host in ordered if self._down_until.get(host, 0) <= now]
        return available or ordered

    def _cool_down(self, host: str) -> None:
        with self._host_lock:
            self._down_until[host] = time.monotonic() + 30.0

    def _fetch_window(self, market_symbol: str, start: date, end: date, adjust: str = "") -> list[list[Any]]:
        parameter = f"{market_symbol},day,{start.isoformat()},{end.isoformat()},640,{adjust}"
        errors: list[str] = []
        # Reserve the second attempt for the fallback provider when available.
        host_attempts = 1 if self.fallback is not None else self.retries
        for host in self._available_hosts()[:host_attempts]:
            self.rate_limiter.wait()
            try:
                response = self._session().get(host + self.PATH, params={"param": parameter}, timeout=(min(self.timeout, 8), self.timeout))
                response.raise_for_status()
                payload = response.json() if response.text.strip() else {}
                data = payload.get("data") if isinstance(payload, dict) else None
                node = data.get(market_symbol) if isinstance(data, dict) else None
                if not isinstance(node, dict):
                    raise RuntimeError("empty or malformed response")
                items = node.get("qfqday" if adjust == "qfq" else "day")
                if not isinstance(items, list):
                    raise RuntimeError("daily K-line list is missing")
                return items
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                errors.append(f"{host}: {type(exc).__name__}: {exc}")
                self._cool_down(host)
        raise RuntimeError("all Tencent K-line hosts failed: " + "; ".join(errors))

    def _tencent_daily_bars(self, symbol: str, start: date, end: date, adjust: str = "") -> pl.DataFrame:
        prefix = self._market_prefix(symbol)
        if prefix == "bj":
            raise ValueError("Tencent historical K-lines do not support BSE")
        rows: list[dict[str, Any]] = []
        cursor = start
        while cursor <= end:
            stop = min(cursor + timedelta(days=699), end)
            items = (self._fetch_window(prefix + symbol, cursor, stop, adjust)
                     if adjust else self._fetch_window(prefix + symbol, cursor, stop))
            for item in items:
                if len(item) < 6:
                    raise RuntimeError(f"Tencent returned a short K-line row: {item!r}")
                rows.append({"symbol": symbol, "date": item[0], "open": item[1], "high": item[3], "low": item[4], "close": item[2], "volume": item[5], "amount": None})
            cursor = stop + timedelta(days=1)
        if not rows:
            return pl.DataFrame(schema=DAILY_SCHEMA)
        return pl.DataFrame(rows).select(pl.col("symbol").cast(pl.String), pl.col("date").str.to_date(), *(pl.col(column).cast(pl.Float64, strict=False) for column in DAILY_SCHEMA if column not in ("symbol", "date"))).unique(["symbol", "date"], keep="last").sort("date")

    def qfq_bars(self, symbol: str, raw: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
        from ..adjustment import align_qfq_cutoff
        return align_qfq_cutoff(self._tencent_daily_bars(symbol, start, end, adjust="qfq"), raw, end)

    def supports(self, symbol: str) -> bool:
        return self._market_prefix(symbol) != "bj"

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        try:
            return self._tencent_daily_bars(symbol, start, end)
        except Exception as exc:
            if self.fallback is None or self.retries < 2:
                raise
            LOG.warning("Tencent failed for %s, falling back: %s", symbol, exc)
            return self.fallback.daily_bars(symbol, start, end)
