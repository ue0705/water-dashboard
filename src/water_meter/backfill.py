"""從官網複製下來的水費列表解析出帳單,供 CLI import-bills 用。

兩種格式各自專用解析:
- taiwanwater: 台水 e 櫃台水費查詢結果列表,每列有「計費時間 2026/09/01-2026/10/31」
- tpwaterworks: 北水處 /WTSVCL023F 頁面,每列只有「115年12月 250 元 10 度 已繳清」
  北水沒給計費起訖日,所以用該月份 1 日前推兩個月當 period_start,當月 1 日當 period_end,
  等 scheduler 抓到真正的起訖日會覆蓋這些近似值。
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date


@dataclass
class ParsedBill:
    period_start: date
    period_end: date
    usage: float
    amount: float
    status: str | None = None
    start_reading: float | None = None
    end_reading: float | None = None


def chain_readings(bills: list[ParsedBill], anchor_end_date: date, anchor_end_reading: float) -> None:
    """已知某一期的本期指針(end_reading),用度數往前後推算其他期的指針。

    周期通常相鄰(最多差一兩天),所以「上一期的本期指針 == 下一期的上期指針」。
    """
    bills.sort(key=lambda b: b.period_end)
    anchor = next((i for i, b in enumerate(bills) if b.period_end == anchor_end_date), None)
    if anchor is None:
        raise ValueError(f"找不到 period_end = {anchor_end_date} 的那一期")
    bills[anchor].end_reading = anchor_end_reading
    bills[anchor].start_reading = anchor_end_reading - bills[anchor].usage
    for i in range(anchor - 1, -1, -1):
        bills[i].end_reading = bills[i + 1].start_reading
        bills[i].start_reading = bills[i].end_reading - bills[i].usage
    for i in range(anchor + 1, len(bills)):
        bills[i].start_reading = bills[i - 1].end_reading
        bills[i].end_reading = bills[i].start_reading + bills[i].usage


def _date(y: int | str, m: int | str, d: int | str) -> date:
    return date(int(y), int(m), int(d))


def parse_taiwanwater(text: str) -> list[ParsedBill]:
    """台水:在每行找「計費時間」那對日期、度數、金額、繳費狀態。"""
    out = []
    for line in text.splitlines():
        if "度" not in line or "元" not in line:
            continue
        m = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})\s*-\s*(\d{4})/(\d{1,2})/(\d{1,2})", line)
        if not m:
            continue
        start = _date(m[1], m[2], m[3])
        end = _date(m[4], m[5], m[6])
        usage_m = re.search(r"(\d+(?:\.\d+)?)\s*度", line)
        # 行內有兩個「度」(不含分攤、含分攤),取其中之一;金額同理,拿第一個「元」就夠
        amount_m = re.search(r"(\d[\d,]*)\s*元", line)
        if not usage_m or not amount_m:
            continue
        status = "已繳" if "已繳" in line else "未繳" if "未繳" in line else None
        out.append(ParsedBill(start, end, float(usage_m[1]), float(amount_m[1].replace(",", "")), status))
    out.sort(key=lambda b: b.period_end)
    return out


# 允許跨行(北水線上頁面每個欄位各一行);懶惰 *?,所以會停在最近的「元」「度」
_ROC_LINE = re.compile(
    r"(\d{2,3})\s*年\s*(\d{1,2})\s*月"
    r"[\s\S]*?(\d[\d,]*)\s*元"
    r"[\s\S]*?(\d+(?:\.\d+)?)\s*度"
    r"([^0-9年]{0,40})"  # 狀態文字,不吃「年」或下一筆開頭的數字
)


def parse_tpwaterworks(text: str) -> list[ParsedBill]:
    """北水:每筆「115年12月 / 250 元 / 10 度 / 已繳清」(可能跨行)。
    period_end 設該月 1 日,period_start 設 2 個月前的 1 日。
    """
    out = []
    for m in _ROC_LINE.finditer(text):
        year = int(m[1]) + 1911   # ROC → AD
        month = int(m[2])
        if month % 2 != 0:
            # 北水固定雙月開帳(2/4/6/8/10/12),奇月的「年月」出自頁面其他說明文字,不是帳單
            continue
        amount = float(m[3].replace(",", ""))
        usage = float(m[4])
        tail = m[5]
        end = _date(year, month, 1)
        pm, py = month - 2, year
        if pm <= 0:
            pm += 12
            py -= 1
        status = "已繳" if "已繳" in tail else "未繳" if "未繳" in tail else None
        out.append(ParsedBill(_date(py, pm, 1), end, usage, amount, status))
    out.sort(key=lambda b: b.period_end)
    return out


PARSERS = {"taiwanwater": parse_taiwanwater, "tpwaterworks": parse_tpwaterworks}
