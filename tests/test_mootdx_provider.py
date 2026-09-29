from __future__ import annotations

from datetime import date

import pandas as pd
import polars as pl

from stock_scanner.providers import MootdxProvider, build_provider


class FakeClient:
    def __init__(self, pages: list[pd.DataFrame | None]) -> None:
        self.pages = pages
        self.calls: list[dict[str, object]] = []

    def bars(self, **kwargs):
        self.calls.append(kwargs)
        return self.pages.pop(0)


def test_mootdx_daily_bars_maps_schema_and_filters_requested_dates() -> None:
    pdf = pd.DataFrame(
        {
            "open": [9.0, 10.0],
            "high": [11.0, 12.0],
            "low": [8.0, 9.0],
            "close": [10.0, 11.0],
            "vol": [100.0, 120.0],
            "amount": [1000.0, 1320.0],
        },
        index=pd.DatetimeIndex(["2024-01-01", "2024-01-02"], name="datetime"),
    )
    client = FakeClient([pdf])
    provider = MootdxProvider(client_factory=lambda: client, requests_per_second=0)

    frame = provider.daily_bars("000001", date(2024, 1, 2), date(2024, 1, 2))

    assert frame.row(0, named=True) == {
        "symbol": "000001",
        "date": date(2024, 1, 2),
        "open": 10.0,
        "high": 12.0,
        "low": 9.0,
        "close": 11.0,
        "volume": 120.0,
        "amount": 1320.0,
    }
    assert client.calls == [
        {"symbol": "000001", "frequency": "day", "start": 0, "offset": 800}
    ]


class FallbackProvider:
    def __init__(self) -> None:
        self.calls = 0

    def stock_list(self) -> pl.DataFrame:
        return pl.DataFrame({"symbol": ["000001"], "name": ["平安银行"]})

    def daily_bars(self, symbol: str, start: date, end: date) -> pl.DataFrame:
        self.calls += 1
        return pl.DataFrame()


def test_mootdx_falls_back_when_client_fails() -> None:
    fallback = FallbackProvider()
    provider = MootdxProvider(
        client_factory=lambda: (_ for _ in ()).throw(RuntimeError("offline")),
        fallback=fallback,
        requests_per_second=0,
    )

    assert provider.daily_bars("000001", date(2024, 1, 1), date(2024, 1, 2)).is_empty()
    assert fallback.calls == 1


def test_auto_provider_builds_mootdx_tencent_akshare_chain(monkeypatch) -> None:
    class FakeAkShare:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

    monkeypatch.setattr("stock_scanner.providers.AkShareProvider", FakeAkShare)

    provider = build_provider("auto")

    assert isinstance(provider, MootdxProvider)
    assert provider.fallback.__class__.__name__ == "TencentProvider"
    assert isinstance(provider.fallback.fallback, FakeAkShare)
