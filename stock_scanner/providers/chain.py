"""A bounded, explicit primary -> backups -> primary request plan."""
from __future__ import annotations
from datetime import date, timedelta
import logging
import polars as pl
from .base import DAILY_SCHEMA, MarketDataProvider

LOG = logging.getLogger(__name__)


class SourceChain:
    def __init__(self, sources: list[tuple[str, MarketDataProvider]],
                 universe: MarketDataProvider, *, retry_primary: bool = True) -> None:
        self.sources = sources
        self.universe = universe
        self.retry_primary = retry_primary

    def stock_list(self) -> pl.DataFrame:
        # Universe metadata uses a different endpoint from daily-price sources.
        return self.universe.stock_list()

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        plan = self.sources + (self.sources[:1] if self.retry_primary else [])
        expected = end
        while expected.weekday() >= 5:
            expected -= timedelta(days=1)
        best = pl.DataFrame(schema=DAILY_SCHEMA)
        errors = []
        empty_response = False
        for index, (name, provider) in enumerate(plan):
            supports = getattr(provider, "supports", lambda _: True)
            if not supports(symbol):
                continue
            try:
                frame = provider.daily_bars(symbol, start, end)
                frame = frame.filter(pl.col("date").is_between(start, end)).sort("date")
                if frame.is_empty():
                    empty_response = True
                    LOG.info("source=%s symbol=%s returned no bars; trying next source", name, symbol)
                    continue
                latest = frame.get_column("date").max()
                if best.is_empty() or (latest, frame.height) > (best.get_column("date").max(), best.height):
                    best = frame
                if latest >= expected:
                    if index:
                        LOG.info("source=%s supplied %s through %s", name, symbol, latest)
                    return frame
                LOG.info("source=%s symbol=%s latest=%s target=%s; trying next source", name, symbol, latest, end)
            except Exception as exc:
                errors.append(f"{name}: {type(exc).__name__}: {exc}")
                LOG.warning("source=%s symbol=%s failed; trying next source: %s", name, symbol, exc)
        if not best.is_empty():
            LOG.warning("symbol=%s latest available=%s target=%s; retaining available bars", symbol, best.get_column("date").max(), end)
            return best
        if empty_response:
            return best
        raise RuntimeError("all daily sources exhausted: " + "; ".join(errors))

    def close(self) -> None:
        for name, provider in self.sources:
            close = getattr(provider, "close", None)
            if close is not None:
                try:
                    close()
                except Exception as exc:
                    LOG.warning("source=%s close failed: %s", name, exc)
