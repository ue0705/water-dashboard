import argparse
import json
import logging
import signal
import sys
import time
from datetime import date
from pathlib import Path

from . import __version__, backfill
from .config import load
from .service import WaterService

LOG = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # INFO 會印出含密鑰的 webhook 網址
    p = argparse.ArgumentParser(prog="water-meter", description="多戶用水量儀表板")
    p.add_argument("--config", help="config.toml 路徑")
    sub = p.add_subparsers(dest="cmd")
    run = sub.add_parser("run", help="啟動儀表板 + 排程(預設)")
    run.add_argument("--dev", action="store_true", help="用 Flask 開發伺服器")
    run.add_argument("--no-schedule", action="store_true", help="不啟動排程(只開 web)")

    fetch = sub.add_parser("fetch", help="立刻抓一次(所有或指定水表)")
    fetch.add_argument("meter_id", nargs="?")

    add = sub.add_parser("add", help="新增一筆讀數")
    add.add_argument("meter_id")
    add.add_argument("value", type=float)
    add.add_argument("--ts")
    add.add_argument("--note", default="")

    imp = sub.add_parser("import-bills", help="從官網複製的清單匯入帳單(backfill)")
    imp.add_argument("meter_id")
    imp.add_argument("path", help="文字檔路徑")
    imp.add_argument("--anchor-end-date", help="已知某一期的 period_end (YYYY-MM-DD),配合 --anchor-end-reading 推算每一期指針")
    imp.add_argument("--anchor-end-reading", type=float)

    sub.add_parser("summary", help="印出各水表摘要")
    sub.add_parser("meters", help="列出登記的水表")

    args = p.parse_args(argv)
    cfg = load(args.config)
    svc = WaterService(cfg)

    if args.cmd == "meters":
        for m in svc.meters:
            print(f"{m.id:20s} {m.name:10s} {m.provider_name:12s} {m.mask()}")
        return

    if args.cmd == "summary":
        out = {m.id: svc.summary(m.id) for m in svc.meters}
        json.dump(out, sys.stdout, ensure_ascii=False, indent=2, default=str)
        print()
        return

    if args.cmd == "add":
        row = svc.add_reading(args.meter_id, args.value, args.ts, note=args.note)
        print(f"#{row['id']} {row['ts']} {row['value']:g} 度 → {row['status']} {row['reason']}")
        return

    if args.cmd == "import-bills":
        meter = svc.meter(args.meter_id)
        if not meter:
            sys.exit(f"沒有水表 {args.meter_id};先設定 WATER_METERS")
        text = Path(args.path).read_text(encoding="utf-8")
        parsed = backfill.PARSERS[meter.provider](text)
        if args.anchor_end_date and args.anchor_end_reading is not None:
            backfill.chain_readings(parsed, date.fromisoformat(args.anchor_end_date), args.anchor_end_reading)
        added = skipped = 0
        for pb in parsed:
            if svc.store.find_bill(meter.id, pb.period_start.isoformat(), pb.period_end.isoformat()):
                skipped += 1
                continue
            svc.add_bill(meter.id, {
                "period_start": pb.period_start.isoformat(),
                "period_end": pb.period_end.isoformat(),
                "usage": pb.usage, "amount": pb.amount,
                "start_reading": pb.start_reading, "end_reading": pb.end_reading,
                "source": meter.provider, "note": f"手動匯入 ({pb.status or ''})",
            })
            added += 1
        print(f"{meter.name}: 匯入 {added} 筆,跳過 {skipped} 筆重複")
        return

    if args.cmd == "fetch":
        targets = [args.meter_id] if args.meter_id else [m.id for m in svc.meters]
        for mid in targets:
            r = svc.fetch_now(mid)
            print(f"{mid}: {'✓' if r['ok'] else '✕'} {r['message']}")
        return

    # 預設 run
    from .dashboard import create_app
    app = create_app(svc)
    sch = None
    if not getattr(args, "no_schedule", False) and svc.meters:
        from .scheduler import start as start_sch
        sch = start_sch(svc, fetch_at=cfg.fetch_at)
    print(f"water-meter {__version__}  http://{cfg.host}:{cfg.port}/  db={cfg.db_path}  水表={len(svc.meters)}")
    try:
        if getattr(args, "dev", False):
            app.run(host=cfg.host, port=cfg.port, debug=True, use_reloader=False)
        else:
            from waitress import serve
            serve(app, host=cfg.host, port=cfg.port)
    finally:
        if sch:
            sch.shutdown(wait=False)


if __name__ == "__main__":
    main()
