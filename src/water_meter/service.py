import logging
import time
from datetime import date, datetime, time as dtime, timedelta

from . import billing, check, fetchers, meters, notify, usage
from .billing import Tariff
from .config import Config
from .reservoir import ReservoirCache
from .storage import Storage

LOG = logging.getLogger(__name__)
FETCH_MAX_AGE = timedelta(hours=26)  # 帳單每天抓,超過一天多沒有紀錄就是排程沒在跑


def parse_ts(s: str | None) -> datetime:
    if not s:
        return datetime.now().replace(microsecond=0)
    return datetime.fromisoformat(s.replace("Z", "")).replace(microsecond=0, tzinfo=None)


class WaterService:
    def __init__(self, cfg: Config, store: Storage | None = None, meter_list: list[meters.Meter] | None = None):
        self.cfg = cfg
        self.store = store or Storage(cfg.db_path)
        self.reservoirs = ReservoirCache(self.store)
        if meter_list is None:
            meter_list = meters.from_env()
        self.meters = meter_list
        for i, m in enumerate(self.meters):
            self.store.upsert_meter(m.id, m.name, m.provider, m.account, i)
        if self.meters:
            self.store.delete_meters_except([m.id for m in self.meters])

    # 設定（每戶獨立)
    def _key(self, meter_id: str, k: str) -> str:
        return f"meter:{meter_id}:{k}"

    def tariff(self, meter_id: str) -> Tariff:
        merged = {**self.cfg.billing, **self.store.get_setting(self._key(meter_id, "billing"), {})}
        return Tariff.from_dict(merged)

    def save_tariff(self, meter_id: str, data: dict) -> Tariff:
        t = Tariff.from_dict({**self.tariff(meter_id).to_dict(), **data})
        self.store.set_setting(self._key(meter_id, "billing"), t.to_dict())
        return t

    def max_per_day(self, meter_id: str) -> float:
        return float(self.store.get_setting(self._key(meter_id, "max_per_day"), self.cfg.max_per_day))

    def save_max_per_day(self, meter_id: str, v: float) -> None:
        self.store.set_setting(self._key(meter_id, "max_per_day"), float(v))

    # 讀數
    def add_reading(self, meter_id: str, value: float, ts: str | None = None, source: str = "manual", note: str = "") -> dict:
        t = parse_ts(ts)
        if t > datetime.now() + timedelta(minutes=10):
            raise ValueError("時間在未來,請檢查日期")
        iso = t.isoformat(sep=" ")
        prev, nxt = self.store.neighbors(meter_id, iso)
        status, reason = check.classify(t, float(value), prev, nxt, self.max_per_day(meter_id))
        rid = self.store.add_reading(meter_id, iso, float(value), source, status, reason, note)
        return self.store.reading(rid)

    def update_reading(self, rid: int, data: dict) -> dict | None:
        row = self.store.reading(rid)
        if not row:
            return None
        fields = {k: data[k] for k in ("value", "ts", "status", "note") if k in data}
        if "ts" in fields:
            fields["ts"] = parse_ts(fields["ts"]).isoformat(sep=" ")
        if ("value" in fields or "ts" in fields) and "status" not in fields:
            t = datetime.fromisoformat(fields.get("ts", row["ts"]))
            prev, nxt = self.store.neighbors(row["meter_id"], t.isoformat(sep=" "), exclude_id=rid)
            fields["status"], fields["reason"] = check.classify(
                t, float(fields.get("value", row["value"])), prev, nxt, self.max_per_day(row["meter_id"])
            )
        elif "status" in fields:
            fields["reason"] = "" if fields["status"] == "ok" else row["reason"] or "手動標記"
        self.store.update_reading(rid, **fields)
        return self.store.reading(rid)

    def points(self, meter_id: str) -> list[usage.Point]:
        return usage.to_points(self.store.readings(meter_id, status="ok"))

    # 帳單
    def add_bill(self, meter_id: str, data: dict) -> dict:
        start_r, end_r = data.get("start_reading"), data.get("end_reading")
        use = data.get("usage")
        if use in (None, "") and start_r not in (None, "") and end_r not in (None, ""):
            use = float(end_r) - float(start_r)
        if use in (None, ""):
            raise ValueError("請填用水度數,或起訖讀數")
        bill = {
            "meter_id": meter_id,
            "period_start": date.fromisoformat(data["period_start"]).isoformat(),
            "period_end": date.fromisoformat(data["period_end"]).isoformat(),
            "start_reading": float(start_r) if start_r not in (None, "") else None,
            "end_reading": float(end_r) if end_r not in (None, "") else None,
            "usage": float(use),
            "amount": float(data["amount"]),
            "source": data.get("source", "manual"),
            "note": data.get("note", ""),
        }
        bid = self.store.add_bill(**bill)
        self._bill_to_readings(bill)
        return {"id": bid, **bill}

    def _bill_to_readings(self, bill: dict) -> None:
        existing = {r["ts"][:10] for r in self.store.readings(bill["meter_id"])}
        for key, day in (("start_reading", bill["period_start"]), ("end_reading", bill["period_end"])):
            if bill.get(key) is not None and day not in existing:
                self.add_reading(bill["meter_id"], bill[key], f"{day} 00:00:00",
                                 source="bill", note=f"由帳單帶入({bill['source']})")

    def bills(self, meter_id: str) -> list[dict]:
        t = self.tariff(meter_id)
        out = []
        for b in self.store.bills(meter_id):
            s, e = date.fromisoformat(b["period_start"]), date.fromisoformat(b["period_end"])
            months = max(round((e - s).days / 30.44), 1)
            calc = billing.water_fee(b["usage"], t, months)
            out.append({**b, "months": months, "calc": calc["total"], "diff": round(b["amount"] - calc["total"])})
        return out

    # 本期
    def period(self, meter_id: str, today: date | None = None) -> tuple[date, date] | None:
        today = today or date.today()
        bills = self.store.bills(meter_id)
        if bills:
            start = date.fromisoformat(bills[0]["period_end"])
        else:
            pts = self.points(meter_id)
            if not pts:
                return None
            start = pts[0][0].date()
        months = self.tariff(meter_id).cycle_months
        end = billing.add_months(start, months)
        while end <= today:
            start, end = end, billing.add_months(end, months)
        return start, end

    def summary(self, meter_id: str, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        pts = self.points(meter_id)
        all_rows = self.store.readings(meter_id)
        last_fetch = self.store.last_success(meter_id)
        result: dict = {
            "latest": None, "last7": 0.0, "month": 0.0, "avg30": None,
            "pending": sum(1 for r in all_rows if r["status"] == "pending"),
            "suspect": sum(1 for r in all_rows if r["status"] == "suspect"),
            "period": None,
            "last_fetch": last_fetch,
        }
        if not pts:
            return result
        last_t, last_v = pts[-1]
        data_end = min(now, last_t)
        result["latest"] = {"ts": last_t.isoformat(sep=" "), "value": last_v}
        result["last7"] = round(usage.usage_between(pts, now - timedelta(days=7), now), 3)
        month_start = datetime.combine(now.date().replace(day=1), dtime.min)
        result["month"] = round(usage.usage_between(pts, month_start, now), 3)
        span_start = max(pts[0][0], data_end - timedelta(days=30))
        span_days = (data_end - span_start).total_seconds() / 86400
        if span_days >= 1:
            result["avg30"] = round(usage.usage_between(pts, span_start, data_end) / span_days, 3)
        per = self.period(meter_id, now.date())
        if per:
            start, end = per
            t = self.tariff(meter_id)
            p_start = datetime.combine(start, dtime.min)
            p_end = datetime.combine(end, dtime.min)
            used = usage.usage_between(pts, p_start, now)
            covered = (data_end - max(p_start, pts[0][0])).total_seconds() / 86400
            projected = None
            if covered >= 1:
                rate = usage.usage_between(pts, max(p_start, pts[0][0]), data_end) / covered
                projected = used + rate * (p_end - max(data_end, p_start)).total_seconds() / 86400
            result["period"] = {
                "start": start.isoformat(), "end": end.isoformat(),
                "days": round((p_end - p_start).total_seconds() / 86400),
                "elapsed": max((now.date() - start).days, 0),
                "usage": round(used, 3),
                "fee": billing.water_fee(used, t),
                "projected_usage": round(projected, 2) if projected is not None else None,
                "projected_fee": billing.water_fee(projected, t) if projected is not None else None,
            }
        return result

    def daily(self, meter_id: str, days: int, today: date | None = None) -> list[dict]:
        today = today or date.today()
        by_day = usage.daily(self.points(meter_id))
        out = []
        for i in range(days - 1, -1, -1):
            d = today - timedelta(days=i)
            row = by_day.get(d)
            out.append({"date": d.isoformat(), "weekday": d.weekday(),
                        "usage": round(row["usage"], 3) if row else None,
                        "estimated": row["estimated"] if row else False})
        return out

    # 抓取
    def meter(self, meter_id: str) -> meters.Meter | None:
        return next((m for m in self.meters if m.id == meter_id), None)

    def sync_status(self) -> dict:
        """逐項列出同步狀態;每戶最近一次抓取與兩座水庫都正常才算 ok。"""
        items = []
        for m in self.meters:
            last, good = next(iter(self.store.fetches(m.id, limit=1)), None), self.store.last_success(m.id)
            error = ""
            if not last:
                error = "還沒有抓取過"
            elif not last["ok"]:
                error = last["message"]
            elif datetime.now() - datetime.fromisoformat(last["ts"]) > FETCH_MAX_AGE:
                error = f"{last['ts'][:16]} 之後沒有再抓取"
            items.append({"name": f"{m.name}帳單", "ok": not error, "last": good and good["ts"], "error": error})
        items += self.reservoirs.status()
        return {"ok": all(x["ok"] for x in items), "items": items}

    def fetch_now(self, meter_id: str) -> dict:
        m = self.meter(meter_id)
        if not m:
            return {"ok": False, "message": f"查無水表 {meter_id}", "added": 0}
        t0 = time.monotonic()
        try:
            res = fetchers.for_meter(m).fetch()
            added = 0
            for fb in res.bills:
                existing = self.store.find_bill(meter_id, fb.period_start.isoformat(), fb.period_end.isoformat())
                if existing:
                    continue
                self.add_bill(meter_id, {
                    "period_start": fb.period_start.isoformat(),
                    "period_end": fb.period_end.isoformat(),
                    "start_reading": fb.start_reading, "end_reading": fb.end_reading,
                    "usage": fb.usage, "amount": fb.amount,
                    "source": m.provider,
                    "note": "線上抓取" + (f" · {fb.status}" if fb.status else ""),
                })
                added += 1
            msg = str(res)
            ok = True
        except fetchers.FetchError as e:
            msg = str(e)
            ok = False
            added = 0
        except Exception as e:
            LOG.exception("fetch 失敗 %s", m.id)
            msg = f"預期外錯誤: {e}"
            ok = False
            added = 0
        dur = int((time.monotonic() - t0) * 1000)
        self.store.log_fetch(meter_id, ok, dur, msg, added)
        if added > 0:
            notify.send(f"💧 {m.name}({m.mask()}) 新帳單:{msg}")
        elif not ok:
            # 錯誤只在第一次失敗時通知,之後重試不吵
            recent = self.store.fetches(meter_id, limit=2)
            if len(recent) < 2 or recent[1]["ok"]:
                notify.send(f"⚠️ {m.name}({m.mask()}) 抓取失敗:{msg}")
        return {"ok": ok, "message": msg, "added": added, "duration_ms": dur}
