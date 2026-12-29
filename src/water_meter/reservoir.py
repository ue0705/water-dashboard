"""水庫蓄水量:經濟部水利署開放資料(免金鑰),記憶體快取 + 最後成功值存 DB。"""

import logging
import threading
import time

import httpx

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
TTL = 30 * 60        # 成功後多久才再抓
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


def _download() -> list[dict]:
    with httpx.Client(timeout=15, follow_redirects=True) as c:
        realtime, daily = c.get(REALTIME), c.get(DAILY)
        realtime.raise_for_status()
        daily.raise_for_status()
        rows = parse(realtime.json(), daily.json())
    if any(r["percent"] is None for r in rows):
        raise ValueError("水利署資料缺少蓄水量或容量")
    return rows


class ReservoirCache:
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._next = 0.0
        self._stale = False

    def get(self) -> dict:
        """抓失敗就回上一次成功的值並標 stale;從沒成功過則 items 為空。"""
        with self._lock:
            if time.monotonic() >= self._next:
                try:
                    self.store.set_setting(_KEY, _download())
                    self._stale, wait = False, TTL
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
                    LOG.warning("水庫資料抓取失敗:%s", e)
                    self._stale, wait = True, RETRY_AFTER
                self._next = time.monotonic() + wait
            return {"items": self.store.get_setting(_KEY, []), "stale": self._stale}
