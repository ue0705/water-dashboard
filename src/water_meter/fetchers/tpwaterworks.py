"""台北自來水事業處（mbr.water.gov.taipei）水費查詢。

公開查詢頁 /WTSVCL023F/Index 接受水號 + 驗證碼(不分大小寫)
驗證碼 /Home/GetValidateCode 是 4 字英數,用 ddddocr 離線辨識。

查詢結果通常只有「本期」一筆帳單；歷史帳單需要登入,之後再做。
"""

import logging
import re
from datetime import date, datetime

import httpx
from bs4 import BeautifulSoup

from .. import backfill
from .base import BaseFetcher, FetchedBill, FetchError, FetchResult

LOG = logging.getLogger(__name__)
BASE = "https://mbr.water.gov.taipei"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129 Safari/537.36"

# 吃「115/10/20」「2026-10-20」「115年10月20日」三種
_ROC = re.compile(r"(\d{2,3})(?:[./-]|年)\s*(\d{1,2})\s*(?:[./-]|月)\s*(\d{1,2})\s*日?")
_WEST = re.compile(r"(20\d{2})(?:[./-]|年)\s*(\d{1,2})\s*(?:[./-]|月)\s*(\d{1,2})\s*日?")
_DATE_IN_LINE = re.compile(r"\d{2,4}(?:[./-]|年)\s*\d{1,2}\s*(?:[./-]|月)\s*\d{1,2}\s*日?")


def _parse_date(s: str) -> date | None:
    s = s.strip()
    m = _WEST.search(s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = _ROC.search(s)
    if m:
        return date(int(m[1]) + 1911, int(m[2]), int(m[3]))
    return None


def _num(s: str) -> float | None:
    m = re.search(r"-?[\d,]+\.?\d*", s.replace("$", ""))
    return float(m.group().replace(",", "")) if m else None


class TpwaterworksFetcher(BaseFetcher):
    def __init__(self, account: str):
        self.account = account.strip().upper()
        self._ocr = None

    def _ocr_impl(self):
        if self._ocr is None:
            import ddddocr
            self._ocr = ddddocr.DdddOcr(show_ad=False)
        return self._ocr

    def fetch(self) -> FetchResult:
        with httpx.Client(base_url=BASE, headers={"User-Agent": UA, "Referer": BASE + "/WTSVCL023F/Index"},
                          timeout=20.0, follow_redirects=True) as c:
            r = c.get("/WTSVCL023F/Index")
            if r.status_code != 200:
                raise FetchError(f"首頁回應 {r.status_code}")
            text = r.text
            token = _extract_token(text)
            if not token:
                # 頁面裡每天都有「每日 23:58-00:13 暫停」的靜態說明,
                # 只有抓不到 token 才代表真的進不去
                if "系統維護" in text or "暫停服務" in text:
                    raise FetchError("網站維護中,稍後再試")
                raise FetchError("找不到 CSRF token,頁面結構可能已變")

            last_err = "驗證碼辨識失敗"
            for attempt in range(10):
                img = c.get("/Home/GetValidateCode").content
                code = self._ocr_impl().classification(img)
                code = re.sub(r"[^A-Za-z0-9]", "", code)[:4]
                if len(code) != 4:
                    last_err = f"驗證碼看不清楚({code!r})"
                    continue
                LOG.info("tpwaterworks 查詢 water_no=%s captcha=%s (第 %d 次)", self._mask(), code, attempt + 1)
                r2 = c.post("/WTSVCL023F", data={
                    "__RequestVerificationToken": token,
                    "WaterNo": self.account,
                    "pCode": code,
                    "action": "query",
                })
                body = r2.text
                if "驗證碼" in body[:3000] and ("錯誤" in body[:3000] or "不正確" in body[:3000] or "不符" in body[:3000]):
                    last_err = "驗證碼錯誤"
                    continue
                if "查無" in body or "找不到" in body:
                    raise FetchError(f"查無此水號({self._mask()}),請核對")
                try:
                    return _parse(body)
                except FetchError as e:
                    # 驗證碼錯時北水會重新顯示查詢表單,底下沒帳單;當 CAPTCHA 錯處理再試一次
                    last_err = f"{e}(可能驗證碼辨識錯)"
                    continue
            raise FetchError(last_err)

    def _mask(self) -> str:
        return self.account if len(self.account) <= 4 else f"{self.account[:2]}***{self.account[-2:]}"


def _extract_token(html: str) -> str | None:
    m = re.search(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"', html)
    return m.group(1) if m else None


def _parse(html: str) -> FetchResult:
    """從北水處水費查詢結果頁抽出帳單。

    結果頁是歷史清單(每行「115年12月 250 元 10 度 已繳清」),沒有計費起訖日,
    用 backfill 的 ROC 月份解析,把每行當一期(period_end=該月 1 日,start=兩個月前)。
    每期的本期指針要從明細頁才有,這裡不填;要補時用資料庫既有讀數錨點往前推。
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)
    parsed = backfill.parse_tpwaterworks(text)
    if parsed:
        bills = [FetchedBill(period_start=p.period_start, period_end=p.period_end,
                             usage=p.usage, amount=p.amount, status=p.status) for p in parsed]
        return FetchResult(bills=bills, end_reading_ts=bills[-1].period_end)

    # 退路:頁面上只有一筆明細(例如直接進單期明細頁)
    text_lines = text
    # 整頁掃一次,每個關鍵詞只取第一個相鄰的值
    def near(keyword: str, parser) -> object:
        for line in text_lines.splitlines():
            if keyword in line:
                tail = line.split(keyword, 1)[1]
                v = parser(tail)
                if v is not None:
                    return v
        # 上下行也找一次
        lines = text_lines.splitlines()
        for i, line in enumerate(lines):
            if keyword in line and i + 1 < len(lines):
                v = parser(lines[i + 1])
                if v is not None:
                    return v
        return None

    amount = near("應繳", _num) or near("金額", _num)
    usage = near("用水度數", _num) or near("本期度數", _num) or near("度數", _num)
    end_reading = near("本期指針", _num) or near("本期指數", _num) or near("本期水表指數", _num) or near("水表指數", _num)
    start_reading = near("上期指針", _num) or near("上期指數", _num) or near("上期水表指數", _num)
    due = near("繳費期限", _parse_date)
    status = None
    for kw in ("繳費狀態", "狀態"):
        for line in text_lines.splitlines():
            if kw in line:
                for s in ("已繳", "未繳", "逾期"):
                    if s in line:
                        status = s
                        break
            if status:
                break
        if status:
            break
    # 計費期間可能寫「115/08/20～115/10/20」或分兩欄
    period_start = period_end = None
    for line in text_lines.splitlines():
        if "計費" in line or "用水期間" in line:
            m = _DATE_IN_LINE.findall(line)
            if len(m) >= 2:
                period_start = _parse_date(m[0])
                period_end = _parse_date(m[1])
                break

    if amount is None or usage is None or period_start is None or period_end is None:
        raise FetchError(f"結果頁沒有完整的帳單欄位(amount={amount} usage={usage} start={period_start} end={period_end})")

    bill = FetchedBill(
        period_start=period_start, period_end=period_end,
        usage=float(usage), amount=float(amount),
        start_reading=start_reading, end_reading=end_reading,
        due_date=due, status=status,
    )
    return FetchResult(bills=[bill], end_reading_ts=period_end)
