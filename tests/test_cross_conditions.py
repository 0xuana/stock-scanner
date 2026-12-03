from datetime import date, timedelta

import polars as pl
import pytest

from stock_scanner.commands import parse_args
from stock_scanner.cross_conditions import CycleCondition, approaching_cross, evaluate_cycle
from stock_updater import UpdateConfig, update_data
from stock_calculator import CalculationConfig, calculate


def lines(gaps=(4.0, 3.0, 2.0, 1.0), crosses=(False, False, False, False)):
    return pl.DataFrame({
        "date": [date(2026, 1, 1) + timedelta(days=i) for i in range(4)],
        "dif": [1.0, 2.0, 3.0, 4.0],
        "dea": [i + 1.0 + gap for i, gap in enumerate(gaps)],
        "golden_cross": list(crosses),
    })


def test_upcoming_requires_monotonic_convergence_and_horizon():
    assert approaching_cross(lines())
    assert not approaching_cross(lines((4, 2, 3, 1)))
    assert not approaching_cross(lines((7, 6, 5, 4)))
    assert not approaching_cross(lines().head(3))
    assert not approaching_cross(lines().with_columns(pl.lit(1.0).alias("dif")))


def test_upcoming_sentinel_and_historical_priority():
    passed, row = evaluate_cycle(lines(), CycleCondition("daily", upcoming=True))
    assert passed
    assert row["daily_golden_cross_date"] == "-1"
    assert row["daily_golden_cross_bars_ago"] == -1
    passed, row = evaluate_cycle(lines(crosses=(True, False, False, False)), CycleCondition("daily", bars=(0, 3), upcoming=True))
    assert passed
    assert row["daily_golden_cross_date"] == "2026-01-01"


def test_window_checks_all_events_and_inclusive_boundaries():
    frame = lines(crosses=(True, False, True, False))
    assert evaluate_cycle(frame, CycleCondition("daily", bars=(3, 3)))[0]
    assert not evaluate_cycle(frame, CycleCondition("daily", bars=(2, 2)))[0]
    assert evaluate_cycle(frame, CycleCondition("daily", dates=(date(2026, 1, 1), date(2026, 1, 1))))[0]
    assert not evaluate_cycle(frame, CycleCondition("daily", bars=(3, 3), bullish=True))[0]
    assert evaluate_cycle(frame, CycleCondition("daily"))[0]


@pytest.mark.parametrize("argv", [[], ["--daily"], ["--daily", "--weekly"],
    ["--daily-bars", "3", "1"], ["--daily-upcoming", "--upcoming-horizon", "nan"]])
def test_cli_rejects_missing_or_invalid_filters(argv):
    with pytest.raises(SystemExit) as exc:
        parse_args("all", argv)
    assert exc.value.code == 2


def test_cli_implicit_cycle_and_update_without_filters():
    args = parse_args("calculate", ["--monthly-bars", "0", "4", "--weekly-upcoming", "--daily"])
    assert [condition.cycle for condition in args.conditions] == ["daily", "weekly", "monthly"]
    assert not args.conditions[0].filters
    assert parse_args("update", []).workers == 24


class FakeProvider:
    def stock_list(self):
        return pl.DataFrame({"symbol": ["000001"], "name": ["示例股票"]})

    def daily_bars(self, symbol, start, end):
        dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(100)]
        closes = [100.0 - i for i in range(50)] + [50.0 + i * 2 for i in range(50)]
        return pl.DataFrame({"symbol": [symbol] * 100, "date": dates,
            "open": closes, "high": closes, "low": closes, "close": closes,
            "volume": [1.0] * 100, "amount": [1.0] * 100})

    def qfq_bars(self, symbol, raw, start, end):
        # This fixture has no corporate actions, so its adjusted prices equal raw prices.
        return raw.filter(pl.col("date").is_between(start, end))


def test_update_then_calculate_offline_and_combine_cycles(tmp_path, monkeypatch):
    data, results = tmp_path / "data", tmp_path / "results"
    failed = update_data(UpdateConfig(data_dir=data, results_dir=results, workers=1), FakeProvider())
    assert failed.is_empty()
    # Calculation must not invoke any provider or quote lookup.
    def no_network(*args, **kwargs):
        raise AssertionError("network access during offline calculation")
    monkeypatch.setattr("requests.sessions.Session.request", no_network)
    conditions = (CycleCondition("daily", bars=(0, 99)), CycleCondition("monthly"))
    matched, failed = calculate(CalculationConfig(conditions, data_dir=data, results_dir=results))
    assert failed.is_empty()
    assert matched.height == 1
    assert "monthly_golden_cross_date" in matched.columns
    assert not any("weekly" in column for column in matched.columns)
    reports = list((results / "html").glob("*_D_0_99-M.html"))
    assert len(reports) == 1
    assert "月线上次金叉时间" in reports[0].read_text()
    # A failing weekly condition rejects the stock even though its daily condition matches.
    matched, _ = calculate(CalculationConfig(conditions + (CycleCondition("weekly", bars=(999, 999)),), data_dir=data, results_dir=results))
    assert matched.is_empty()
