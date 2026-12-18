from .base import BaseFetcher, FetchedBill, FetchError, FetchResult  # noqa: F401
from .taiwanwater import TaiwanwaterFetcher
from .tpwaterworks import TpwaterworksFetcher

FETCHERS = {"tpwaterworks": TpwaterworksFetcher, "taiwanwater": TaiwanwaterFetcher}


def for_meter(meter) -> BaseFetcher:
    cls = FETCHERS.get(meter.provider)
    if cls is None:
        raise FetchError(f"沒有 {meter.provider} 的抓取器")
    return cls(meter.account)
