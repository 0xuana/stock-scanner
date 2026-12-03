"""Convert a complete raw-price history to a single forward-adjusted basis."""
from __future__ import annotations
from datetime import date
import polars as pl

ADJUSTMENTS = ("qfq", "none")


def apply_qfq(daily: pl.DataFrame, factors: pl.DataFrame, end: date) -> pl.DataFrame:
    """Normalize cumulative factors at the cutoff; keep volume and amount unchanged."""
    daily = daily.filter(pl.col("date") <= end).sort("date")
    factors = factors.filter(pl.col("date") <= end).sort("date")
    if factors.is_empty():
        raise ValueError("no adjustment factors available for the requested cutoff")
    if factors.filter(pl.col("factor").is_null() | ~pl.col("factor").is_finite() | (pl.col("factor") <= 0)).height:
        raise ValueError("adjustment factors must be positive and finite")
    anchor = factors.get_column("factor").tail(1).item()
    result = daily.join_asof(factors.rename({"factor": "_qfq_factor"}), on="date", strategy="backward")
    if result.get_column("_qfq_factor").null_count():
        raise ValueError("adjustment factors do not cover the raw price history")
    return result.with_columns(
        (pl.col(column) * pl.col("_qfq_factor") / anchor).alias(column)
        for column in ("open", "high", "low", "close")
    ).drop("_qfq_factor")


def align_qfq_cutoff(adjusted: pl.DataFrame, raw: pl.DataFrame, end: date) -> pl.DataFrame:
    """Align a remote QFQ history to the requested cutoff, not future corporate actions."""
    adjusted = adjusted.filter(pl.col("date") <= end).sort("date")
    if adjusted.is_empty():
        return adjusted
    overlap = adjusted.select("date", pl.col("close").alias("adjusted_close")).join(
        raw.filter(pl.col("date") <= end).select("date", pl.col("close").alias("raw_close")), on="date"
    ).sort("date")
    if overlap.is_empty():
        raise ValueError("adjusted and raw histories have no common anchor date")
    latest = overlap.row(-1, named=True)
    if latest["adjusted_close"] <= 0 or latest["raw_close"] <= 0:
        raise ValueError("invalid forward-adjustment anchor price")
    scale = latest["raw_close"] / latest["adjusted_close"]
    return adjusted.with_columns((pl.col(key) * scale).alias(key) for key in ("open", "high", "low", "close"))
