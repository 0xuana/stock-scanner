"""Configurable MACD event selection, without network or storage access."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import math

import polars as pl


@dataclass(frozen=True)
class CycleCondition:
    cycle: str
    bars: tuple[int, int] | None = None
    dates: tuple[date, date] | None = None
    upcoming: bool = False
    bullish: bool = False

    @property
    def filters(self) -> bool:
        return self.bars is not None or self.dates is not None or self.upcoming or self.bullish

    def __post_init__(self) -> None:
        if self.cycle not in ("daily", "weekly", "monthly"):
            raise ValueError("unknown cycle")
        if self.bars is not None and not 0 <= self.bars[0] <= self.bars[1]:
            raise ValueError("bar range must satisfy 0 <= MIN <= MAX")
        if self.dates is not None and self.dates[0] > self.dates[1]:
            raise ValueError("date range must satisfy START <= END")


def validate_conditions(conditions: tuple[CycleCondition, ...]) -> None:
    if not any(condition.filters for condition in conditions):
        raise ValueError("at least one filtering condition is required; display-only cycles do not count")
    if len({condition.cycle for condition in conditions}) != len(conditions):
        raise ValueError("each cycle may be selected only once")


def approaching_cross(frame: pl.DataFrame, steps: int = 3, horizon: float = 2) -> bool:
    """Estimate convergence from the last steps + 1 bars; no future prices used."""
    if steps < 1 or not math.isfinite(horizon) or horizon <= 0:
        raise ValueError("convergence steps and horizon must be positive and finite")
    if frame.height < steps + 1:
        return False
    recent = frame.tail(steps + 1).to_dicts()
    values = [row[key] for row in recent for key in ("dif", "dea")]
    if any(value is None or not math.isfinite(float(value)) for value in values):
        return False
    gaps = [row["dea"] - row["dif"] for row in recent]
    if not all(gap > 0 for gap in gaps):
        return False
    if not all(left > right for left, right in zip(gaps, gaps[1:])):
        return False
    if recent[-1]["dif"] <= recent[-2]["dif"]:
        return False
    speed = (gaps[0] - gaps[-1]) / steps
    return gaps[-1] / speed <= horizon


def evaluate_cycle(
    frame: pl.DataFrame, condition: CycleCondition, steps: int = 3, horizon: float = 2
) -> tuple[bool, dict[str, object]]:
    """Match any cross in the requested window and report the latest actual cross."""
    frame = frame.sort("date")
    crosses = [(index, row["date"]) for index, row in enumerate(frame.to_dicts()) if row["golden_cross"]]
    last = crosses[-1] if crosses else None
    prefix = condition.cycle
    report: dict[str, object] = {
        f"{prefix}_golden_cross_date": last[1].isoformat() if last else None,
        f"{prefix}_golden_cross_bars_ago": frame.height - 1 - last[0] if last else None,
        f"{prefix}_status": "已金叉" if last else "无历史金叉",
    }
    if frame.is_empty():
        return not condition.filters, report
    latest = frame.row(-1, named=True)
    has_window = condition.bars is not None or condition.dates is not None
    historical = has_window and any(
        (condition.bars is None or condition.bars[0] <= frame.height - 1 - index <= condition.bars[1])
        and (condition.dates is None or condition.dates[0] <= day <= condition.dates[1])
        for index, day in crosses
    )
    upcoming = condition.upcoming and approaching_cross(frame, steps, horizon)
    event_pass = historical or upcoming if has_window or condition.upcoming else True
    matched = event_pass and (not condition.bullish or latest["dif"] >= latest["dea"])
    if latest["dif"] < latest["dea"] and last:
        report[f"{prefix}_status"] = "金叉后已死叉"
    if upcoming and not historical:
        report.update({
            f"{prefix}_golden_cross_date": "-1",
            f"{prefix}_golden_cross_bars_ago": -1,
            f"{prefix}_status": "即将金叉",
        })
    return bool(matched), report
