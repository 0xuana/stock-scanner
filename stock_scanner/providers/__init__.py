"""Market-data providers and the default fallback chain."""

from .akshare import AkShareProvider
from .base import DAILY_SCHEMA, MarketDataProvider, RateLimiter
from .tencent import TencentProvider


SOURCE_NAMES = ("baostock", "sina", "akshare", "tencent")


def build_provider(source: str = "auto", *, timeout: float = 20.0, retries: int = 2,
                   requests_per_second: float = 12.0) -> MarketDataProvider:
    from .baostock import BaoStockProvider
    from .sina import SinaProvider
    from .chain import SourceChain
    primary = "baostock" if source == "auto" else source
    backups = SOURCE_NAMES
    names = list(dict.fromkeys((primary, *(name for name in backups if name != primary))))
    if any(name not in SOURCE_NAMES for name in names):
        raise ValueError("unknown data source")
    factories = {
        "baostock": lambda: BaoStockProvider(timeout=timeout, retries=1, requests_per_second=requests_per_second),
        "sina": lambda: SinaProvider(timeout=timeout, requests_per_second=min(requests_per_second, 1)),
        "akshare": lambda: AkShareProvider(timeout=timeout, retries=1, requests_per_second=min(requests_per_second, 3)),
        "tencent": lambda: TencentProvider(timeout=timeout, retries=1, requests_per_second=requests_per_second),
    }
    universe = AkShareProvider(timeout=timeout, retries=2, requests_per_second=min(requests_per_second, 3))
    return SourceChain([(name, factories[name]()) for name in names], universe, retry_primary=True)


__all__ = ["AkShareProvider", "DAILY_SCHEMA", "MarketDataProvider", "RateLimiter", "TencentProvider", "build_provider"]
