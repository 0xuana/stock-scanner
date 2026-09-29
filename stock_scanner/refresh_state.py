"""Persist per-symbol market-data validation times between scans."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

import polars as pl

SHANGHAI = ZoneInfo("Asia/Shanghai")
MARKET_DATA_READY = time(15, 10)
REFRESH_SCHEMA = {
    "symbol": pl.String,
    "checked_end": pl.Date,
    "checked_at": pl.String,
    "next_refresh_at": pl.String,
}


def next_refresh_time(now: datetime) -> datetime:
    """Return the next weekday close after which a completed daily bar may exist."""
    local_now = now.astimezone(SHANGHAI)
    candidate = datetime.combine(local_now.date(), MARKET_DATA_READY, SHANGHAI)
    if local_now >= candidate:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


class RefreshState:
    """Read and atomically write results/data_refresh.parquet."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = Lock()
        self._rows: dict[str, dict[str, object]] = {}
        if self.path.exists():
            frame = pl.read_parquet(self.path)
            self._rows = {str(row["symbol"]): row for row in frame.iter_rows(named=True)}

    def should_refresh(self, symbol: str, end: date, now: datetime) -> bool:
        with self._lock:
            row = self._rows.get(symbol)
        if row is None:
            return True
        checked_end = row["checked_end"]
        if end < now.astimezone(SHANGHAI).date() and checked_end < end:
            return True
        return now >= datetime.fromisoformat(str(row["next_refresh_at"]))

    def mark_checked(self, symbol: str, end: date, now: datetime) -> None:
        checked_at = now.astimezone(SHANGHAI)
        with self._lock:
            self._rows[symbol] = {
                "symbol": symbol,
                "checked_end": end,
                "checked_at": checked_at.isoformat(),
                "next_refresh_at": next_refresh_time(checked_at).isoformat(),
            }

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        frame = (
            pl.DataFrame(list(self._rows.values()), schema=REFRESH_SCHEMA)
            if self._rows
            else pl.DataFrame(schema=REFRESH_SCHEMA)
        )
        temporary = self.path.with_suffix(".parquet.tmp")
        frame.sort("symbol").write_parquet(temporary, compression="zstd")
        temporary.replace(self.path)
