from datetime import datetime


def classify(ts: datetime, value: float, prev: dict | None, nxt: dict | None, max_per_day: float) -> tuple[str, str]:
    """回傳 (status, reason)。只有 ok 的讀數會算進用量。"""
    if prev and value < prev["value"] - 1e-9:
        return "suspect", f"比前一筆 {prev['value']:g} 小，水表不會倒退"
    if nxt and value > nxt["value"] + 1e-9:
        return "suspect", f"比後一筆 {nxt['value']:g} 大"
    if prev:
        days = max((ts - datetime.fromisoformat(prev["ts"])).total_seconds() / 86400, 1 / 24)
        rate = (value - prev["value"]) / days
        if rate > max_per_day:
            return "pending", f"平均每天 {rate:.1f} 度，超過上限 {max_per_day:g}"
    return "ok", ""
