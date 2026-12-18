"""台灣自來水公司(www.water.gov.tw) 水費查詢。

2026-12 這個查詢頁顯示「系統維護中」,連欄位都看不到。先放偵測:
抓到維護頁就回報 FetchError;待站方恢復再補上真正的 POST 流程。
"""

import logging

import httpx

from .base import BaseFetcher, FetchError, FetchResult

LOG = logging.getLogger(__name__)
BASE = "https://www.water.gov.tw"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129 Safari/537.36"


class TaiwanwaterFetcher(BaseFetcher):
    def __init__(self, account: str):
        self.account = account.strip().upper()

    def fetch(self) -> FetchResult:
        with httpx.Client(base_url=BASE, headers={"User-Agent": UA}, timeout=20.0, follow_redirects=True) as c:
            r = c.get("/ch/EQuery/WaterFeeQuerySearch", params={"nodeid": 753})
            text = r.text
            if "系統維護" in text or "暫時無法連線" in text:
                raise FetchError("台水網站系統維護中,稍後再試")
            raise FetchError(
                "台水查詢頁已恢復,但抓取器還沒實作。"
                "請執行 `uv run water-meter inspect-taiwanwater` 收集頁面樣本,我才能解析出欄位名稱。"
            )
