import hmac
from datetime import datetime, timedelta, timezone

from flask import Flask, abort, jsonify, render_template, request

from . import __build_time__, __version__
from .service import WaterService

_TAIPEI = timezone(timedelta(hours=8))


def _build_time_local() -> str:
    """BUILD_TIME 是 UTC ISO (e.g. 2026-12-22T10:50:00Z);轉成台北 YYYY-MM-DD HH:MM。"""
    try:
        return datetime.strptime(__build_time__, "%Y-%m-%dT%H:%M:%SZ") \
            .replace(tzinfo=timezone.utc).astimezone(_TAIPEI).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return __build_time__


def create_app(svc: WaterService) -> Flask:
    app = Flask(__name__)

    def bad(msg: str, code: int = 400):
        return jsonify({"error": msg}), code

    def meter_id() -> str:
        m = request.args.get("meter") or (request.get_json(silent=True) or {}).get("meter_id")
        if not m and svc.meters:
            m = svc.meters[0].id
        if not m or not svc.meter(m):
            abort(404, "找不到這戶水表")
        return m

    @app.errorhandler(404)
    def _404(e):
        return jsonify({"error": str(getattr(e, "description", e))}), 404

    @app.get("/")
    def index():
        return render_template("dashboard.html", version=__version__, build_time=_build_time_local())

    @app.get("/api/version")
    def version():
        return jsonify({"version": __version__, "build_time": __build_time__})

    @app.get("/api/meters")
    def meters():
        return jsonify([{"id": m.id, "name": m.name, "provider": m.provider,
                         "provider_name": m.provider_name, "account": m.mask()} for m in svc.meters])

    @app.get("/api/reservoirs")
    def get_reservoirs():
        return jsonify(svc.reservoirs.get())

    @app.get("/api/reservoirs/history")
    def reservoir_history():
        return jsonify(svc.reservoirs.history(min(max(request.args.get("days", 30, type=int), 0), 3650)))

    @app.get("/api/sync")
    def sync_status():
        return jsonify(svc.sync_status())

    @app.get("/api/summary")
    def summary():
        return jsonify(svc.summary(meter_id()))

    @app.get("/api/daily")
    def daily():
        days = min(max(request.args.get("days", 90, type=int), 7), 730)
        return jsonify(svc.daily(meter_id(), days))

    @app.get("/api/trend")
    def trend():
        mid = meter_id()
        days = request.args.get("days", 365, type=int)
        since = (datetime.now() - timedelta(days=days)).isoformat(sep=" ")
        rows = [r for r in svc.store.readings(mid, status="ok") if r["ts"] >= since]
        return jsonify([{"ts": r["ts"], "value": r["value"]} for r in rows])

    @app.get("/api/readings")
    def readings():
        return jsonify(svc.store.readings(meter_id(), limit=request.args.get("limit", 200, type=int), desc=True))

    @app.post("/api/readings")
    def add_reading():
        mid = meter_id()
        body = request.get_json(silent=True) or {}
        try:
            row = svc.add_reading(mid, float(body["value"]), body.get("ts"), "manual", body.get("note", ""))
        except (KeyError, TypeError):
            return bad("請填正確的讀數與時間")
        except ValueError as e:
            return bad(str(e) if "未來" in str(e) else "請填正確的讀數與時間")
        return jsonify(row), 201

    @app.patch("/api/readings/<int:rid>")
    def edit_reading(rid: int):
        body = request.get_json(silent=True) or {}
        if "status" in body and body["status"] not in ("ok", "pending", "suspect"):
            return bad("status 只能是 ok / pending / suspect")
        try:
            row = svc.update_reading(rid, body)
        except (TypeError, ValueError):
            return bad("讀數或時間格式不對")
        return jsonify(row) if row else bad("找不到這筆讀數", 404)

    @app.delete("/api/readings/<int:rid>")
    def delete_reading(rid: int):
        svc.store.delete_reading(rid)
        return "", 204

    @app.post("/api/ingest")
    def ingest():
        token = svc.cfg.ingest_token
        if not token:
            return bad("尚未設定 INGEST_TOKEN,感測器推送關閉中", 403)
        given = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given, token):
            return bad("token 不正確", 401)
        body = request.get_json(silent=True) or {}
        mid = body.get("meter_id")
        if not mid or not svc.meter(mid):
            return bad("請在 body 指定存在的 meter_id")
        try:
            row = svc.add_reading(mid, float(body["value"]), body.get("ts"), body.get("source", "sensor"))
        except (KeyError, TypeError, ValueError):
            return bad("需要 value(累積度數),ts 可省略")
        return jsonify(row), 201

    @app.get("/api/bills")
    def bills():
        return jsonify(svc.bills(meter_id()))

    @app.post("/api/bills")
    def add_bill():
        mid = meter_id()
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(svc.add_bill(mid, body)), 201
        except KeyError as e:
            return bad(f"缺少欄位 {e.args[0]}")
        except (TypeError, ValueError) as e:
            return bad(str(e) or "帳單格式不對")

    @app.delete("/api/bills/<int:bid>")
    def delete_bill(bid: int):
        svc.store.delete_bill(bid)
        return "", 204

    @app.get("/api/settings")
    def settings():
        mid = meter_id()
        return jsonify({"billing": svc.tariff(mid).to_dict(), "max_per_day": svc.max_per_day(mid)})

    @app.put("/api/settings")
    def save_settings():
        mid = meter_id()
        body = request.get_json(silent=True) or {}
        try:
            if "billing" in body:
                svc.save_tariff(mid, body["billing"])
            if "max_per_day" in body:
                svc.save_max_per_day(mid, body["max_per_day"])
        except (TypeError, ValueError):
            return bad("設定格式不對")
        return settings()

    @app.get("/api/fetches")
    def fetches():
        return jsonify(svc.store.fetches(meter_id(), limit=30))

    @app.post("/api/fetch")
    def fetch_now():
        return jsonify(svc.fetch_now(meter_id()))

    return app
