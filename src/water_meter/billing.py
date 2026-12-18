import calendar
from dataclasses import asdict, dataclass, field
from datetime import date


@dataclass
class Tariff:
    cycle_months: int = 2
    basic_fee_per_month: float = 17.85
    tiers: list[list[float]] = field(default_factory=lambda: [[10, 7.35], [30, 9.45], [50, 11.55], [0, 12.075]])
    surcharge_per_unit: float = 0.5
    sewer_per_unit: float = 0.0

    @classmethod
    def from_dict(cls, d: dict) -> "Tariff":
        known = {k: d[k] for k in asdict(cls()) if k in d}
        t = cls(**known)
        t.cycle_months = int(t.cycle_months)
        t.tiers = [[float(u), float(p)] for u, p in t.tiers]
        return t

    def to_dict(self) -> dict:
        return asdict(self)


def water_fee(usage: float, tariff: Tariff, months: int | None = None) -> dict:
    """依分段累進算一期水費。tiers 的上限是「每月」度數，依計費月數放大。"""
    months = months or tariff.cycle_months
    remaining, lower, volume = max(usage, 0.0), 0.0, 0.0
    for upper, price in tariff.tiers:
        if remaining <= 0:
            break
        cap = remaining if upper <= 0 else min(remaining, upper * months - lower)
        cap = max(cap, 0.0)
        volume += cap * price
        remaining -= cap
        lower += cap
    basic = tariff.basic_fee_per_month * months
    surcharge = usage * tariff.surcharge_per_unit
    sewer = usage * tariff.sewer_per_unit
    return {
        "basic": round(basic, 2),
        "volume": round(volume, 2),
        "surcharge": round(surcharge, 2),
        "sewer": round(sewer, 2),
        "total": round(basic + volume + surcharge + sewer),
    }


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))
