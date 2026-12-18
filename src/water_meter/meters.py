"""水表登記表。

來源優先序:
1. 環境變數 WATER_METERS="id:name:provider:account,..."
2. config.toml 的 [[meters]] 段（之後用）
3. 若兩者皆無,回傳空；dashboard 會提示使用者設定

provider: tpwaterworks（台北自來水事業處）或 taiwanwater（台灣自來水公司）
"""

import os
from dataclasses import dataclass

PROVIDERS = {"tpwaterworks": "台北自來水事業處", "taiwanwater": "台灣自來水公司"}


@dataclass(frozen=True)
class Meter:
    id: str
    name: str
    provider: str
    account: str

    @property
    def provider_name(self) -> str:
        return PROVIDERS.get(self.provider, self.provider)

    def mask(self) -> str:
        """帳號遮罩,寫 log 時不要露整組。"""
        a = self.account
        return a if len(a) <= 4 else f"{a[:2]}***{a[-2:]}"


def from_env(raw: str | None = None) -> list[Meter]:
    raw = (raw if raw is not None else os.environ.get("WATER_METERS", "")).strip()
    if not raw:
        return []
    out = []
    for i, part in enumerate(raw.split(",")):
        pieces = [p.strip() for p in part.split(":")]
        if len(pieces) != 4 or not all(pieces):
            raise ValueError(f"WATER_METERS 第 {i+1} 段格式錯誤,要 id:name:provider:account")
        mid, name, provider, account = pieces
        if provider not in PROVIDERS:
            raise ValueError(f"meter {mid}: provider 必須是 {'/'.join(PROVIDERS)},不是 {provider}")
        out.append(Meter(mid, name, provider, account))
    return out
