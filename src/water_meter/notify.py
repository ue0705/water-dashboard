"""Discord webhook 通知。沒設 webhook 就不發,不會 raise。"""

import logging
import os

import httpx

LOG = logging.getLogger(__name__)


def send(text: str, webhook: str | None = None) -> bool:
    """有送達才回 True。"""
    hook = webhook or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not hook:
        return False
    try:
        r = httpx.post(hook, json={"content": text[:1900]}, timeout=10.0)
        r.raise_for_status()
        return True
    except Exception as e:
        # 不印 e:httpx 的錯誤訊息會帶出整條 webhook 網址
        code = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else ""
        LOG.warning("Discord 通知失敗: %s %s", type(e).__name__, code)
        return False
