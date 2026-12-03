"""Market-data providers and the default fallback chain."""

from .akshare import AkShareProvider
from .base import DAILY_SCHEMA, MarketDataProvider, RateLimiter
from .tencent import TencentProvider


def build_provider(source: str = "auto", *, timeout: float = 20.0, retries: int = 2, requests_per_second: float = 12.0) -> MarketDataProvider:
    if source == "baostock":
        from .baostock import BaoStockProvider
        return BaoStockProvider(timeout=timeout, retries=retries, requests_per_second=requests_per_second)
    akshare = AkShareProvider(timeout=timeout, retries=retries, requests_per_second=min(requests_per_second, 3.0))
    if source == "akshare":
        return akshare
    # One Tencent attempt followed by one AkShare attempt: never nested retries.
    fallback = AkShareProvider(timeout=timeout, retries=1, requests_per_second=min(requests_per_second, 3.0))
    tencent = TencentProvider(timeout=timeout, retries=retries, requests_per_second=requests_per_second, fallback=fallback)
    if source == "tencent":
        return tencent
    if source != "auto":
        raise ValueError(f"unknown data source: {source}")
    return tencent


__all__ = ["AkShareProvider", "DAILY_SCHEMA", "MarketDataProvider", "RateLimiter", "TencentProvider", "build_provider"]
