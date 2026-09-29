from __future__ import annotations

from datetime import date, datetime

from stock_scanner.refresh_state import RefreshState, SHANGHAI, next_refresh_time


def test_next_refresh_after_friday_close_is_monday_close() -> None:
    now = datetime(2026, 9, 25, 18, 0, tzinfo=SHANGHAI)

    assert next_refresh_time(now) == datetime(2026, 9, 28, 15, 10, tzinfo=SHANGHAI)


def test_saved_check_skips_requests_until_next_close(tmp_path) -> None:
    path = tmp_path / "results" / "data_refresh.parquet"
    friday_evening = datetime(2026, 9, 25, 18, 0, tzinfo=SHANGHAI)
    state = RefreshState(path)
    assert state.should_refresh("000001", date(2026, 9, 25), friday_evening)

    state.mark_checked("000001", date(2026, 9, 25), friday_evening)
    state.write()
    restored = RefreshState(path)

    assert not restored.should_refresh(
        "000001",
        date(2026, 9, 28),
        datetime(2026, 9, 28, 9, 20, tzinfo=SHANGHAI),
    )
    assert restored.should_refresh(
        "000001",
        date(2026, 9, 28),
        datetime(2026, 9, 28, 15, 10, tzinfo=SHANGHAI),
    )


def test_historical_end_extension_forces_validation(tmp_path) -> None:
    path = tmp_path / "data_refresh.parquet"
    now = datetime(2026, 9, 29, 10, 0, tzinfo=SHANGHAI)
    state = RefreshState(path)
    state.mark_checked("000001", date(2024, 1, 1), now)

    assert state.should_refresh("000001", date(2024, 1, 2), now)
