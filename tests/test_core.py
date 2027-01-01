import re
import subprocess
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from water_meter import backfill, billing, meters, notify, reservoir, scheduler, usage
from water_meter.billing import Tariff
from water_meter.check import classify
from water_meter.config import Config
from water_meter.dashboard import create_app
from water_meter.fetchers import taiwanwater as tw
from water_meter.fetchers.taiwanwater import TaiwanwaterFetcher
from water_meter.fetchers.tpwaterworks import _parse, _parse_date, _extract_token
from water_meter.service import WaterService


DEMO_METERS = [
    meters.Meter("yangmingshan", "陽明山", "tpwaterworks", "V000000000"),
    meters.Meter("linkou", "林口", "taiwanwater", "CC000000000"),
]


@pytest.fixture
def svc(tmp_path):
    cfg = Config(host="127.0.0.1", port=0, data_dir=tmp_path, max_per_day=5.0,
                 billing={}, ingest_token="secret", fetch_at="12:00")
    return WaterService(cfg, meter_list=DEMO_METERS)


def test_daily_splits_gap_evenly():
    pts = [(datetime(2026, 1, 1), 100.0), (datetime(2026, 1, 3), 102.0)]
    d = usage.daily(pts)
    assert d[date(2026, 1, 1)]["usage"] == pytest.approx(1.0)
    assert d[date(2026, 1, 2)]["usage"] == pytest.approx(1.0)
    assert d[date(2026, 1, 1)]["estimated"]


def test_daily_drops_partial_edges():
    pts = [(datetime(2026, 1, 1, 8), 100.0), (datetime(2026, 1, 2, 8), 100.6), (datetime(2026, 1, 3, 8), 101.0)]
    assert list(usage.daily(pts)) == [date(2026, 1, 2)]


def test_fee_tiers_scale_with_months():
    t = Tariff(cycle_months=2, basic_fee_per_month=17.85,
               tiers=[[10, 7.35], [30, 9.45], [50, 11.55], [0, 12.075]],
               surcharge_per_unit=0.5, sewer_per_unit=0)
    fee = billing.water_fee(30, t)
    assert fee["volume"] == pytest.approx(20 * 7.35 + 10 * 9.45)
    assert fee["basic"] == pytest.approx(35.7)
    big = billing.water_fee(150, t)
    assert big["volume"] == pytest.approx(20 * 7.35 + 40 * 9.45 + 40 * 11.55 + 50 * 12.075)


def test_add_months_clamps_day():
    assert billing.add_months(date(2026, 12, 31), 2) == date(2027, 2, 28)


def test_classify_rules():
    prev = {"ts": "2026-01-01 00:00:00", "value": 100.0}
    assert classify(datetime(2026, 1, 2), 99.0, prev, None, 5)[0] == "suspect"
    assert classify(datetime(2026, 1, 2), 106.0, prev, None, 5)[0] == "pending"
    assert classify(datetime(2026, 1, 2), 100.8, prev, None, 5) == ("ok", "")


def test_suspect_reading_excluded(svc):
    svc.add_reading("linkou", 100, "2026-01-01 08:00")
    assert svc.add_reading("linkou", 90, "2026-01-02 08:00")["status"] == "suspect"
    svc.add_reading("linkou", 101, "2026-01-03 08:00")
    assert [p[1] for p in svc.points("linkou")] == [100, 101]


def test_meters_from_env_parses_and_rejects_bad():
    ms = meters.from_env("a:A:tpwaterworks:V1,b:B:taiwanwater:CC2")
    assert [m.id for m in ms] == ["a", "b"]
    assert ms[0].mask() == "V1"
    with pytest.raises(ValueError):
        meters.from_env("x:Y:unknown:Z")
    with pytest.raises(ValueError):
        meters.from_env("bad-format")


def test_backfill_taiwanwater_parses_and_chains():
    text = (
        "2026/12\t20度\t20度\t400元\t400元\t2026/12/ 1\t已繳\t\t\t\t\t2026/09/01-2026/10/31\n"
        "2026/10\t22度\t22度\t440元\t440元\t2026/10/ 1\t已繳\t\t\t\t\t2026/07/01-2026/08/31\n"
    )
    bills = backfill.parse_taiwanwater(text)
    assert [(b.period_end.isoformat(), b.usage, b.amount) for b in bills] == [
        ("2026-08-31", 22.0, 440.0), ("2026-10-31", 20.0, 400.0)]
    backfill.chain_readings(bills, date(2026, 10, 31), 500)
    assert bills[-1].start_reading == 480 and bills[-1].end_reading == 500
    assert bills[0].start_reading == 458 and bills[0].end_reading == 480


def test_backfill_tpwaterworks_parses_roc_dates():
    text = "115年12月\t250 元\t10 度\t已繳清\n114年10月\t200 元\t8 度\t已繳清\n"
    bills = backfill.parse_tpwaterworks(text)
    assert [(b.period_start.isoformat(), b.period_end.isoformat(), b.usage, b.amount) for b in bills] == [
        ("2025-08-01", "2025-10-01", 8.0, 200.0),
        ("2026-10-01", "2026-12-01", 10.0, 250.0),
    ]


def test_backfill_tpwaterworks_ignores_odd_months():
    # 頁面說明文字可能提到奇月(例如「115年09月已停辦」),不該被當成帳單
    text = "115年09月\t\t500 元\t\t20 度\t停辦\n115年12月\t250 元\t10 度\t已繳清\n"
    assert [b.period_end.isoformat() for b in backfill.parse_tpwaterworks(text)] == ["2026-12-01"]


def test_tpwaterworks_parse_from_pasted_detail():
    html = """
    <html><body>
    本期指針 300<br>上期指針 290<br>
    本期實際用水度數 10<br>
    用水計費期間 115年09月01日~115年10月31日<br>
    應繳總金額 250<br>繳費期限 115年12月15日<br>繳費狀態 已繳
    </body></html>
    """
    r = _parse(html)
    assert len(r.bills) == 1
    b = r.bills[0]
    assert b.usage == 10 and b.amount == 250 and b.end_reading == 300 and b.start_reading == 290
    assert b.period_start == date(2026, 9, 1) and b.period_end == date(2026, 10, 31)
    assert b.status == "已繳"


def test_tpwaterworks_token_and_date():
    html = '<input type="hidden" name="__RequestVerificationToken" value="abc123" />'
    assert _extract_token(html) == "abc123"
    assert _parse_date("115/12/01") == date(2026, 12, 1)
    assert _parse_date("2026-12-01") == date(2026, 12, 1)


def test_taiwanwater_extract_token_and_guid():
    html = (
        '<input name="__RequestVerificationToken" type="hidden" value="tk_xyz" />'
        '<input name="model.Index" type="hidden" value="dcf630ae-16f8-4fb5-b4dd-335c6a948b57" />'
    )
    assert tw._extract_token(html) == "tk_xyz"
    assert tw._extract_guid(html) == "dcf630ae-16f8-4fb5-b4dd-335c6a948b57"


def test_taiwanwater_parse_table():
    html = """
    <table class="block_table inquiry_table view"><thead><tr><th>繳費年月</th></tr></thead>
    <tbody>
      <tr>
        <td>2026/12</td><td>20度</td><td>20度</td><td>400元</td><td>400元</td>
        <td>2026/12/ 1</td><td>已繳</td><td></td><td>2度</td><td>-9.09%</td><td></td>
        <td>2026/09/01-2026/10/31</td><td><button>檢視</button></td>
      </tr>
      <tr>
        <td>2026/10</td><td>22度</td><td>22度</td><td>440元</td><td>440元</td>
        <td>2026/10/ 1</td><td>已繳</td><td></td><td>0度</td><td>0.00%</td><td></td>
        <td>2026/07/01-2026/08/31</td><td><button>檢視</button></td>
      </tr>
    </tbody></table>
    """
    r = tw._parse(html)
    assert len(r.bills) == 2
    b = r.bills[-1]
    assert b.period_start == date(2026, 9, 1) and b.period_end == date(2026, 10, 31)
    assert b.usage == 20.0 and b.amount == 400.0 and b.status == "已繳"


def test_taiwanwater_fetcher_detects_maintenance(monkeypatch):
    class FakeResp: status_code = 200; text = "系統維護中。本頁面正在進行定期維護"
    class FakeClient:
        def __init__(self, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, *a, **k): return FakeResp()
    monkeypatch.setattr("water_meter.fetchers.taiwanwater.httpx.Client", FakeClient)
    with pytest.raises(Exception, match="維護"):
        TaiwanwaterFetcher("CC1").fetch()


def test_summary_projection_per_meter(svc):
    svc.add_reading("linkou", 100, "2026-12-01 00:00")
    svc.add_reading("linkou", 110, "2026-12-11 00:00")
    s = svc.summary("linkou", now=datetime(2026, 12, 11))
    assert s["month"] == pytest.approx(10)
    assert s["avg30"] == pytest.approx(1.0)
    # 另一戶無資料不受影響
    assert svc.summary("yangmingshan")["latest"] is None


def test_api_routes(svc):
    c = create_app(svc).test_client()
    assert c.get("/api/meters").json[0]["id"] == "yangmingshan"
    assert c.post("/api/readings?meter=linkou", json={"value": 10, "ts": "2026-12-01T08:00"}).status_code == 201
    assert c.get("/api/readings?meter=linkou").json[0]["value"] == 10
    assert c.get("/api/readings?meter=does-not-exist").status_code == 404
    assert c.post("/api/ingest", json={"meter_id": "linkou", "value": 11, "ts": "2026-12-02T08:00"},
                  headers={"Authorization": "Bearer secret"}).status_code == 201
    assert c.post("/api/ingest", json={"meter_id": "linkou", "value": 11}).status_code == 401
    assert c.get("/").status_code == 200
    assert c.put("/api/settings?meter=linkou",
                 json={"billing": {"basic_fee_per_month": 66.15}}).json["billing"]["basic_fee_per_month"] == 66.15
    # 設定是每戶獨立
    assert c.get("/api/settings?meter=yangmingshan").json["billing"]["basic_fee_per_month"] != 66.15


def test_bill_fetch_dedup_uses_store(svc):
    svc.add_bill("linkou", {"period_start": "2026-09-01", "period_end": "2026-10-31",
                            "usage": 20, "amount": 400, "source": "taiwanwater"})
    assert svc.store.find_bill("linkou", "2026-09-01", "2026-10-31") is not None
    assert svc.store.find_bill("linkou", "2026-07-01", "2026-08-31") is None


def _reservoir_rows():
    rt = [{"reservoiridentifier": c, "observationtime": t, "effectivewaterstoragecapacity": v,
           "waterlevel": "100", "accumulaterainfallincatchment": ""}
          for c, t, v in [("10201", "2026-01-02T09:00:00", "1010"), ("10201", "2026-01-02T08:00:00", "500"),
                          ("10201", "2026-01-02T10:00:00", ""), ("10205", "2026-01-02T09:00:00", "750")]]
    daily = [{"reservoiridentifier": c, "datetime": "2026-01-01T00:00:00", "capacity": "1000",
              "nwlmax": "120", "inflow": i, "outflowtotal": "30"} for c, i in [("10201", "20"), ("10205", "")]]
    return rt, daily


def test_reservoir_parse_uses_latest_valid_row():
    shimen, feitsui = reservoir.parse(*_reservoir_rows())
    assert shimen["ts"] == "2026-01-02T09:00:00"  # 略過較新但空白的一筆
    assert shimen["percent"] == 100 and shimen["volume"] == 1010  # 百分比封頂,蓄水量照實
    assert shimen["net"] == -10 and shimen["rain"] is None
    assert feitsui["percent"] == 75 and feitsui["net"] is None
    assert reservoir.parse([], [])[0]["percent"] is None


def test_reservoir_api_caches_and_falls_back(svc, monkeypatch):
    calls = []

    def ok():
        calls.append(1)
        rows = _reservoir_rows()
        return reservoir.parse(*rows), reservoir.parse_history(*rows)

    def down():
        raise reservoir.httpx.ConnectError("down")

    def restarted():
        return create_app(WaterService(svc.cfg, store=svc.store, meter_list=DEMO_METERS)).test_client()

    monkeypatch.setattr(reservoir, "_download", down)
    assert restarted().get("/api/reservoirs").json == {"items": [], "stale": True}
    monkeypatch.setattr(reservoir, "_download", ok)
    c = restarted()
    assert c.get("/api/reservoirs").json["stale"] is False
    c.get("/api/reservoirs")
    assert len(calls) == 1
    # 重啟後站方掛掉:用 DB 裡上一次的值
    monkeypatch.setattr(reservoir, "_download", down)
    d = restarted().get("/api/reservoirs").json
    assert d["stale"] is True and d["items"][1]["percent"] == 75


def test_storage_waits_for_busy_database(svc):
    assert svc.store._conn().execute("PRAGMA busy_timeout").fetchone()[0] == 30000


def test_sync_status_reports_each_failure(svc, monkeypatch):
    c = create_app(svc).test_client()

    def errors():
        return {x["name"]: x["error"] for x in c.get("/api/sync").json["items"] if not x["ok"]}

    assert len(errors()) == 4  # 兩戶與兩座水庫都還沒抓過

    def good(age=0):
        ts = (datetime.now() - timedelta(hours=age)).isoformat(timespec="seconds")
        return lambda: ([{"id": "shimen", "ts": ts}, {"id": "feitsui", "ts": ts}], [])

    def down():
        raise reservoir.httpx.ConnectError("down")

    def after(download):
        monkeypatch.setattr(reservoir, "_download", download)
        svc.reservoirs.get(force=True)
        return errors()

    for m in svc.meters:
        svc.store.log_fetch(m.id, True, 1, "ok", 0)
    assert after(good()) == {}
    d = c.get("/api/sync").json
    assert d["ok"] and len(d["items"]) == 4 and all(x["last"] for x in d["items"])
    assert "連不上" in after(down)["石門水庫"]
    assert c.get("/api/sync").json["items"][2]["last"]  # 失敗時仍看得到上次成功時間
    assert "觀測時間停在" in after(good(age=5))["翡翠水庫"]  # 網站正常但停更
    assert after(good()) == {}
    with svc.store._conn() as conn:  # 排程停擺:最後一次成功是兩天前
        conn.execute("UPDATE fetches SET ts = datetime('now', 'localtime', '-2 days') WHERE meter_id = 'linkou'")
    assert list(errors()) == ["林口帳單"]
    svc.store.log_fetch("linkou", False, 1, "網站維護中", 0)
    assert errors() == {"林口帳單": "網站維護中"}


def test_scheduler_fetches_reservoirs_on_start(svc, monkeypatch):
    done = threading.Event()
    monkeypatch.setattr(svc.reservoirs, "hourly", done.set)
    sch = scheduler.start(svc)
    try:
        assert done.wait(5)
        nxt = sch.get_job("reservoirs").next_run_time
        assert nxt.minute == 35
    finally:
        sch.shutdown(wait=False)


def test_reservoir_history_accumulates_and_thins_to_daily(svc, monkeypatch):
    rows = _reservoir_rows()
    hist = reservoir.parse_history(*rows)
    assert [h["ts"][11:13] for h in hist if h["id"] == "shimen"] == ["09", "08"]  # 空白那筆不存
    monkeypatch.setattr(reservoir, "_download", lambda: (reservoir.parse(*rows), hist))
    svc.reservoirs.get(force=True)
    svc.reservoirs.get(force=True)  # 重抓不重複
    assert [p["volume"] for p in svc.store.levels("shimen", "")] == [500, 1010]
    assert [p["volume"] for p in svc.store.levels("shimen", "", daily=True)] == [1010]
    d = create_app(svc).test_client().get("/api/reservoirs/history?days=0").json
    assert [r["id"] for r in d] == ["shimen", "feitsui"] and d[1]["points"][-1]["capacity"] == 1000


@pytest.mark.parametrize("kind,expect", [
    ("connect", "連不上網站"), ("http", "HTTP 503"), ("format", "格式不符"), ("frozen", "沒有更新")])
def test_reservoir_alerts_once_after_a_day(svc, monkeypatch, kind, expect):
    sent, clock = [], [datetime(2026, 1, 2, 9, 35)]

    class FakeNow(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    def download():
        if kind == "connect":
            raise reservoir.httpx.ConnectTimeout("t")
        if kind == "http":
            req = reservoir.httpx.Request("GET", "https://example.com")
            raise reservoir.httpx.HTTPStatusError("x", request=req, response=reservoir.httpx.Response(503, request=req))
        if kind == "format":
            raise ValueError("缺欄位")
        return good()

    def good(ts="2026-01-02T09:00:00"):
        items = reservoir.parse(*_reservoir_rows())
        return [{**i, "ts": ts} for i in items], []

    monkeypatch.setattr(reservoir, "datetime", FakeNow)
    monkeypatch.setattr(notify, "send", lambda text: sent.append(text) or len(sent) > 1)  # 第一次沒送達
    monkeypatch.setattr(reservoir, "_download", good)
    svc.reservoirs.hourly()
    monkeypatch.setattr(reservoir, "_download", download)
    for _ in range(23):
        clock[0] += timedelta(hours=1)
        svc.reservoirs.hourly()
        svc.reservoirs.hourly()  # 同一小時重啟不重複計數
    assert sent == []
    cache = reservoir.ReservoirCache(svc.store)  # 重啟後計數還在
    for _ in range(5):
        clock[0] += timedelta(hours=1)
        cache.hourly()
    assert len(sent) == 2 and "24 次" in sent[0] and expect in sent[1]  # 送達後不再重複
    monkeypatch.setattr(reservoir, "_download", lambda: good("2026-01-03T20:00:00"))
    cache.hourly()
    assert len(sent) == 3 and "恢復" in sent[2]


def test_notify_never_logs_webhook(monkeypatch, caplog):
    def fail(url, **k):
        req = notify.httpx.Request("POST", url)
        return notify.httpx.Response(404, request=req)
    monkeypatch.setattr(notify.httpx, "post", fail)
    assert notify.send("x", "https://example.com/fake-secret") is False
    assert "404" in caplog.text and "fake-secret" not in caplog.text


def test_repo_has_no_real_identifiers():
    """真實水號、內網 IP 不進 git;範例一律用假值。"""
    root = Path(__file__).resolve().parents[1]
    names = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout.split("\0")
    leaks = []
    for name in filter(None, names):
        path = root / name
        if name == "uv.lock" or not path.is_file():
            continue
        for m in re.finditer(r"(?<![A-Za-z0-9])[A-Z]{1,2}(\d{8,9})(?!\d)", path.read_text("utf-8", "ignore")):
            if m.group(1).strip("0"):
                leaks.append(name)  # 只報檔名,不把水號印進 log
        # 內網位址只放 deploy.env;文件一律用 192.168.1.10
        text = path.read_text("utf-8", "ignore")
        if set(re.findall(r"192\.168\.\d+\.\d+", text)) - {"192.168.1.10"}:
            leaks.append(name)
    assert not leaks, f"疑似真實水號或內網 IP,請改放 .env / deploy.env:{sorted(set(leaks))}"
