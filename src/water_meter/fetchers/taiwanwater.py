"""台灣自來水公司(www.water.gov.tw)水費查詢。

查詢頁 /ch/EQuery/WaterFeeQuery?nodeId=753 提供表單:
  - __RequestVerificationToken (CSRF)
  - model.Index (每列水號的 GUID,必須回傳)
  - model[guid].SiteNo / UserNo / CheckNo / allNo
  - VerificationCode (驗證碼:5 碼純數字 GIF)
送到 /ch/EQuery/WaterFeeQuerySearch?nodeid=753(注意 nodeid 全小寫),
回傳頁包含 table.inquiry_table,每列有「計費時間 YYYY/MM/DD-YYYY/MM/DD」,
交給 backfill.parse_taiwanwater 解析。
"""

import logging
import re
import uuid

import httpx
from bs4 import BeautifulSoup

from .. import backfill
from .base import BaseFetcher, FetchedBill, FetchError, FetchResult

LOG = logging.getLogger(__name__)
BASE = "https://www.water.gov.tw"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129 Safari/537.36"


class TaiwanwaterFetcher(BaseFetcher):
    def __init__(self, account: str):
        self.account = account.strip().upper()
        self._ocr = None

    def _ocr_impl(self):
        if self._ocr is None:
            import ddddocr
            self._ocr = ddddocr.DdddOcr(show_ad=False)
        return self._ocr

    def fetch(self) -> FetchResult:
        with httpx.Client(
            base_url=BASE,
            headers={"User-Agent": UA, "Referer": BASE + "/ch/EQuery/WaterFeeQuery?nodeId=753"},
            timeout=20.0,
            follow_redirects=True,
        ) as c:
            r = c.get("/ch/EQuery/WaterFeeQuery", params={"nodeId": 753})
            if r.status_code != 200 or "系統維護" in r.text or "暫時無法連線" in r.text:
                raise FetchError("台水網站系統維護中,稍後再試")
            token = _extract_token(r.text)
            guid = _extract_guid(r.text)
            if not token or not guid:
                raise FetchError("找不到 CSRF token 或 model.Index,頁面結構可能已變")

            last_err = "驗證碼辨識失敗"
            for attempt in range(10):
                img = c.get("/ch/EQuery/VerificationCode", params={"_": str(uuid.uuid4())}).content
                code = re.sub(r"\D", "", self._ocr_impl().classification(img))[:5]
                if len(code) != 5:
                    last_err = f"驗證碼看不清楚({code!r})"
                    continue
                LOG.info("taiwanwater 查詢 %s captcha=%s (第 %d 次)", self._mask(), code, attempt + 1)
                data = {
                    "__RequestVerificationToken": token,
                    "model.Index": guid,
                    f"model[{guid}].SiteNo": self.account[:2],
                    f"model[{guid}].UserNo": self.account[2:10],
                    f"model[{guid}].CheckNo": self.account[10:],
                    f"model[{guid}].allNo": self.account,
                    "VerificationCode": code,
                    "ChangeVerificationCode": "/ch/EQuery/ChangeVerificationCode",
                    "PlaySpeechUrl": "/ch/EQuery/PlaySpeech",
                }
                r2 = c.post("/ch/EQuery/WaterFeeQuerySearch", params={"nodeid": 753}, data=data)
                body = r2.text
                if "驗證碼" in body[:5000] and ("不正確" in body[:5000] or "錯誤" in body[:5000]):
                    last_err = "驗證碼錯誤"
                    continue
                if "水號不正確" in body[:5000] or "查無" in body[:5000] or "找不到" in body[:5000]:
                    raise FetchError(f"查無或水號不正確({self._mask()})")
                try:
                    return _parse(body)
                except FetchError as e:
                    last_err = f"{e}(可能驗證碼辨識錯)"
                    continue
            raise FetchError(last_err)

    def _mask(self) -> str:
        return self.account if len(self.account) <= 4 else f"{self.account[:2]}***{self.account[-2:]}"


def _extract_token(html: str) -> str | None:
    m = re.search(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"', html)
    return m.group(1) if m else None


def _extract_guid(html: str) -> str | None:
    # model.Index 隱藏欄位,值是每列的 GUID;第一個就是我們要查的那列
    m = re.search(r'name="model\.Index"[^>]*value="([0-9a-f-]{36})"', html)
    return m.group(1) if m else None


def _parse(html: str) -> FetchResult:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_=re.compile(r"inquiry_table|block_table"))
    if not table:
        raise FetchError("找不到查詢結果表格")
    rows_text = []
    for tr in table.select("tbody tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if cells:
            rows_text.append(" ".join(cells))
    text = "\n".join(rows_text)
    parsed = backfill.parse_taiwanwater(text)
    if not parsed:
        raise FetchError("結果表格解析不出帳單")
    bills = [
        FetchedBill(
            period_start=p.period_start,
            period_end=p.period_end,
            usage=p.usage,
            amount=p.amount,
            status=p.status,
        )
        for p in parsed
    ]
    return FetchResult(bills=bills, end_reading_ts=bills[-1].period_end)
