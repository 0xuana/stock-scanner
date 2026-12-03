"""Price context columns using the original three-calendar-month convention."""
from __future__ import annotations

import calendar
import polars as pl

PRICE_SCHEMA = {
    "three_month_low_distance_pct": pl.Float64,
    "latest_close": pl.Float64,
    "three_month_low": pl.Float64,
    "three_month_low_date": pl.Date,
}


def price_context(daily: pl.DataFrame) -> dict[str, object]:
    daily = daily.sort("date")
    latest = daily.row(-1, named=True)
    latest_date = latest["date"]
    month_number = latest_date.year * 12 + latest_date.month - 1 - 3
    year, month_zero = divmod(month_number, 12)
    month = month_zero + 1
    cutoff = latest_date.replace(year=year, month=month,
        day=min(latest_date.day, calendar.monthrange(year, month)[1]))
    recent = daily.filter(pl.col("date") >= cutoff)
    low = recent.get_column("low").min()
    low_date = (recent.filter(pl.col("low") == low).get_column("date").max()
                if low is not None else None)
    close = float(latest["close"])
    return {
        "three_month_low_distance_pct": (close - low) / low * 100 if low is not None and low > 0 else None,
        "latest_close": close,
        "three_month_low": low,
        "three_month_low_date": low_date,
    }
