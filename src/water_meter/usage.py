"""把零散的累積讀數換算成每日用量。

手動抄表可能隔好幾天才一筆，兩筆之間的用量依時間平均分到每一天，
並標成「估算」；之後接感測器、讀數變密時，估算的比例自然會下降。
"""

from bisect import bisect_right
from datetime import date, datetime, time, timedelta

ESTIMATE_SPAN = timedelta(hours=26)

Point = tuple[datetime, float]


def to_points(readings: list[dict]) -> list[Point]:
    pts = sorted((datetime.fromisoformat(r["ts"]), float(r["value"])) for r in readings)
    return pts


def value_at(points: list[Point], t: datetime) -> float | None:
    """t 時刻的累積度數（線性內插）；超出資料範圍時取最近一端。"""
    if not points:
        return None
    times = [p[0] for p in points]
    i = bisect_right(times, t)
    if i == 0:
        return points[0][1]
    if i == len(points):
        return points[-1][1]
    (t0, v0), (t1, v1) = points[i - 1], points[i]
    if t1 == t0:
        return v1
    return v0 + (v1 - v0) * (t - t0).total_seconds() / (t1 - t0).total_seconds()


def usage_between(points: list[Point], start: datetime, end: datetime) -> float:
    a, b = value_at(points, start), value_at(points, end)
    if a is None or b is None:
        return 0.0
    return max(b - a, 0.0)


def daily(points: list[Point]) -> dict[date, dict]:
    """{日期: {"usage": 度, "estimated": bool}}，只含有資料覆蓋的日子。"""
    out: dict[date, dict] = {}
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        span = (t1 - t0).total_seconds()
        if span <= 0:
            continue
        delta = max(v1 - v0, 0.0)
        estimated = (t1 - t0) > ESTIMATE_SPAN
        d = t0.date()
        while d <= t1.date():
            day_start = datetime.combine(d, time.min)
            lo, hi = max(t0, day_start), min(t1, day_start + timedelta(days=1))
            if hi > lo:
                row = out.setdefault(d, {"usage": 0.0, "estimated": False})
                row["usage"] += delta * (hi - lo).total_seconds() / span
                row["estimated"] = row["estimated"] or estimated
            d += timedelta(days=1)
    # 頭尾那天只涵蓋部分時段（例如今天只到早上抄表），畫出來會像用量驟降，所以不列入
    if points:
        for t in (points[0][0], points[-1][0]):
            if t.time() != time.min:
                out.pop(t.date(), None)
    return out
