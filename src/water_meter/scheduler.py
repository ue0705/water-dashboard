"""每日中午自動抓取。失敗會在同一天內重試幾次,避免站方短暫維護錯過。"""

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

LOG = logging.getLogger(__name__)


def start(svc, fetch_at: str = "12:00", retry_minutes: tuple[int, ...] = (30, 90, 240)) -> BackgroundScheduler:
    """回傳 scheduler;caller 用 shutdown() 關掉(通常不會,因為是 daemon)。"""
    hour, minute = (int(x) for x in fetch_at.split(":"))
    sch = BackgroundScheduler(timezone="Asia/Taipei", daemon=True)

    def run_all(label: str) -> None:
        LOG.info("[%s] 排程啟動,共 %d 戶", label, len(svc.meters))
        for meter in svc.meters:
            res = svc.fetch_now(meter.id)
            LOG.info("[%s] %s(%s): %s", label, meter.name, meter.mask(), res["message"])

    sch.add_job(run_all, CronTrigger(hour=hour, minute=minute), args=["noon"], id="noon", replace_existing=True)
    for i, m in enumerate(retry_minutes):
        h, mi = divmod(hour * 60 + minute + m, 60)
        sch.add_job(run_all, CronTrigger(hour=h % 24, minute=mi), args=[f"retry-{i+1}"],
                    id=f"retry-{i+1}", replace_existing=True)
    sch.start()
    LOG.info("排程已啟動,每天 %s 抓取,失敗重試 %s 分鐘後", fetch_at, retry_minutes)
    return sch
