"""Discord webhook 通知。沒設 webhook 就不發,不會 raise。"""

import logging
import os

import httpx

LOG = logging.getLogger(__name__)


def send(text: str, webhook: str | None = None) -> None:
    hook = webhook or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not hook:
        return
    try:
        r = httpx.post(hook, json={"content": text[:1900]}, timeout=10.0)
        r.raise_for_status()
    except Exception as e:
        LOG.warning("Discord 通知失敗: %s", e)
