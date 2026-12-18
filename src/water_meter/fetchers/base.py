from dataclasses import dataclass, field
from datetime import date


@dataclass
class FetchedBill:
    period_start: date
    period_end: date
    usage: float
    amount: float
    end_reading: float | None = None
    start_reading: float | None = None
    due_date: date | None = None
    status: str | None = None


@dataclass
class FetchResult:
    bills: list[FetchedBill] = field(default_factory=list)
    end_reading_ts: date | None = None
    raw_note: str = ""

    def __str__(self) -> str:
        if not self.bills:
            return "沒有新帳單"
        b = self.bills[-1]
        return f"取得 {len(self.bills)} 筆帳單；最新 {b.period_start}～{b.period_end} 用 {b.usage:g} 度、{int(b.amount):,} 元"


class FetchError(Exception):
    """站方給的錯誤:維護中、水號錯、驗證碼失敗等。"""


class BaseFetcher:
    def fetch(self) -> FetchResult: ...
