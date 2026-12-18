import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Config:
    host: str
    port: int
    data_dir: Path
    max_per_day: float
    billing: dict
    ingest_token: str
    fetch_at: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "water.db"


def load(path: str | Path | None = None) -> Config:
    path = Path(path or os.environ.get("WATER_CONFIG", "config.toml"))
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    dash = raw.get("dashboard", {})
    data_dir = Path(os.environ.get("WATER_DATA_DIR", raw.get("storage", {}).get("data_dir", "data")))
    return Config(
        host=dash.get("host", "0.0.0.0"),
        port=int(dash.get("port", 8790)),
        data_dir=data_dir,
        max_per_day=float(raw.get("check", {}).get("max_per_day", 5.0)),
        billing=raw.get("billing", {}),
        ingest_token=os.environ.get("INGEST_TOKEN", ""),
        fetch_at=raw.get("schedule", {}).get("fetch_at", "12:00"),
    )
