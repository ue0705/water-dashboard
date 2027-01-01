"""水庫蓄水量:經濟部水利署開放資料(免金鑰)。

站方每小時一筆、只留最近 24 小時,所以排程每小時抓一次並把逐時值累積在 DB;
中斷不超過 24 小時的缺口,下次抓取會自動補上。
"""

import logging
import threading
import time
from datetime import datetime, timedelta

import httpx

from . import notify

LOG = logging.getLogger(__name__)

_API = "https://opendata.wra.gov.tw/api/v2/"
REALTIME = _API + "2be9044c-6e44-4856-aad5-dd108c2e6679?format=JSON"  # 水庫水情(每小時)
DAILY = _API + "51023e88-4c76-4dbc-bbb9-470da690d539?format=JSON"     # 水庫每日營運狀況

# id 對應前端插畫;serves 是頁面上標示的供水對象
RESERVOIRS = [
    {"id": "shimen", "code": "10201", "name": "石門水庫", "serves": "林口"},
    {"id": "feitsui", "code": "10205", "name": "翡翠水庫", "serves": "陽明山"},
]
_KEY = "reservoirs"
_AT = "reservoirs_at"  # 最後一次抓取成功的時間
_WATCH = "reservoirs_watch"  # 連續失敗計數,存 DB 以免重啟歸零
ALERT_AFTER = 24     # 連續幾次每小時抓取沒有新資料就發 Discord
TTL = 30 * 60        # 成功後多久才再抓
MAX_AGE = timedelta(hours=3)  # 站方每小時一筆、約半小時後上架,超過這麼久就是停更
RETRY_AFTER = 5 * 60  # 失敗後多久才再試,避免一直打站方


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse(realtime: list[dict], daily: list[dict]) -> list[dict]:
    """合併兩份資料。蓄水量單位為萬立方公尺;缺值一律 None。"""
    out = []
    for r in RESERVOIRS:
        rows = [x for x in realtime if x.get("reservoiridentifier") == r["code"]
                and _num(x.get("effectivewaterstoragecapacity")) is not None]
        days = [x for x in daily if x.get("reservoiridentifier") == r["code"]]
        now = max(rows, key=lambda x: x["observationtime"], default={})
        day = max(days, key=lambda x: x["datetime"], default={})
        volume, capacity = _num(now.get("effectivewaterstoragecapacity")), _num(day.get("capacity"))
        inflow, outflow = _num(day.get("inflow")), _num(day.get("outflowtotal"))
        out.append({
            "id": r["id"], "name": r["name"], "serves": r["serves"],
            "volume": volume, "capacity": capacity,
            # 滿水位時蓄水量可能略高於公告容量,比照官方顯示上限 100%
            "percent": round(min(volume / capacity * 100, 100), 1) if volume is not None and capacity else None,
            "level": _num(now.get("waterlevel")), "full_level": _num(day.get("nwlmax")),
            "rain": _num(now.get("accumulaterainfallincatchment")),
            "net": round(inflow - outflow, 2) if inflow is not None and outflow is not None else None,
            "net_date": day.get("datetime", "")[:10] or None,
            "ts": now.get("observationtime"),
        })
    return out


def parse_history(realtime: list[dict], daily: list[dict]) -> list[dict]:
    """逐時蓄水量,供走勢圖累積。空值與 0(站方缺測)略過。"""
    out = []
    for item in parse(realtime, daily):
        code = next(r["code"] for r in RESERVOIRS if r["id"] == item["id"])
        for x in realtime:
            volume = _num(x.get("effectivewaterstoragecapacity"))
            if x.get("reservoiridentifier") == code and volume and item["capacity"]:
                out.append({"id": item["id"], "ts": x["observationtime"], "volume": volume, "capacity": item["capacity"]})
    return out


def _download() -> tuple[list[dict], list[dict]]:
    with httpx.Client(timeout=15, follow_redirects=True) as c:
        realtime, daily = c.get(REALTIME), c.get(DAILY)
        realtime.raise_for_status()
        daily.raise_for_status()
        rt, day = realtime.json(), daily.json()
    rows = parse(rt, day)
    if any(r["percent"] is None for r in rows):
        raise ValueError("水利署資料缺少蓄水量或容量")
    return rows, parse_history(rt, day)


def _reason(e: Exception) -> str:
    """給人看的原因,用來分辨網站掛了還是改格式。"""
    if isinstance(e, httpx.HTTPStatusError):
        return f"網站回應 HTTP {e.response.status_code}(網站異常,或 API 網址變了)"
    if isinstance(e, httpx.HTTPError):
        return f"連不上網站({type(e).__name__})"
    return f"網站有回應,但內容格式不符(可能改了格式,或是維護頁):{type(e).__name__} {str(e)[:120]}"


class ReservoirCache:
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._next = 0.0
        self._stale = False
        self._error = ""

    def get(self, force: bool = False) -> dict:
        """抓失敗就回上一次成功的值並標 stale;從沒成功過則 items 為空。"""
        with self._lock:
            if force or time.monotonic() >= self._next:
                try:
                    items, history = _download()
                    self.store.save_levels(history)
                    self.store.set_setting(_KEY, items)
                    self.store.set_setting(_AT, datetime.now().isoformat(sep=" ", timespec="seconds"))
                    self._stale, self._error, wait = False, "", TTL
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
                    LOG.warning("水庫資料抓取失敗:%s", e)
                    self._stale, self._error, wait = True, _reason(e), RETRY_AFTER
                self._next = time.monotonic() + wait
            return {"items": self.store.get_setting(_KEY, []), "stale": self._stale}

    def status(self) -> list[dict]:
        """每座水庫的同步狀態。只看已知狀態,不會觸發抓取。"""
        items = {r["id"]: r for r in self.store.get_setting(_KEY, [])}
        last, out = self.store.get_setting(_AT, None), []
        for r in RESERVOIRS:
            error, ts = "", items.get(r["id"], {}).get("ts")
            if self._stale or not ts:
                error = self._error or "還沒有抓到資料"
            elif datetime.now() - datetime.fromisoformat(ts) > MAX_AGE:
                error = f"觀測時間停在 {ts[:16].replace('T', ' ')}"
            out.append({"name": r["name"], "ok": not error, "last": last, "error": error})
        return out

    def hourly(self) -> None:
        """排程用:抓一次,並記錄連續幾次沒拿到新觀測值;滿 ALERT_AFTER 次發一次 Discord。"""
        items = self.get(force=True)["items"]
        latest = min((r["ts"] for r in items), default="")  # 任一座停更都算
        w = self.store.get_setting(_WATCH, {"fails": 0, "ts": "", "hour": "", "alerted": False})
        if not self._error and latest > w["ts"]:
            if w["alerted"]:
                notify.send(f"✅ 水庫資料恢復正常,最新觀測時間 {latest.replace('T', ' ')}")
            self.store.set_setting(_WATCH, {"fails": 0, "ts": latest, "hour": "", "alerted": False})
            return
        hour = datetime.now().strftime("%Y-%m-%dT%H")
        if hour != w["hour"]:  # 重啟也會抓一次,同一小時只算一次
            w["fails"], w["hour"] = w["fails"] + 1, hour
        reason = self._error or "網站正常回應,但觀測時間沒有更新"
        LOG.warning("水庫連續 %d 次沒有新資料:%s", w["fails"], reason)
        if w["fails"] >= ALERT_AFTER and not w["alerted"]:
            # 沒送達就不標記,下個小時再試
            w["alerted"] = notify.send(
                f"⚠️ 水庫資料已連續 {w['fails']} 次(每小時一次)抓不到新資料\n原因:{reason}\n"
                f"最後觀測時間:{latest.replace('T', ' ') or '無'}\n檢查網址:<{REALTIME}>\n<{DAILY}>")
        self.store.set_setting(_WATCH, w)

    def history(self, days: int) -> list[dict]:
        """days=0 為全部。超過 31 天改為每日一點,免得圖太密。"""
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds") if days else ""
        daily = days == 0 or days > 31
        if days == 0:  # 剛開始累積時,「全部」仍用逐時值才看得出變化
            oldest = [p[0]["ts"] for r in RESERVOIRS if (p := self.store.levels(r["id"], ""))]
            daily = bool(oldest) and datetime.now() - datetime.fromisoformat(min(oldest)) > timedelta(days=31)
        return [{"id": r["id"], "name": r["name"], "serves": r["serves"], "daily": daily,
                 "points": self.store.levels(r["id"], since, daily)} for r in RESERVOIRS]
