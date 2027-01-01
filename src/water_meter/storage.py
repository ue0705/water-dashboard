import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meters (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL,
    account TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    value REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'ok',
    reason TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_readings_meter_ts ON readings(meter_id, ts);
CREATE TABLE IF NOT EXISTS bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_id TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    start_reading REAL,
    end_reading REAL,
    usage REAL NOT NULL,
    amount REAL NOT NULL,
    due_date TEXT,
    status TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    note TEXT NOT NULL DEFAULT '',
    UNIQUE(meter_id, period_start, period_end)
);
CREATE TABLE IF NOT EXISTS fetches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_id TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    ok INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    bills_added INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_fetches_meter_ts ON fetches(meter_id, ts DESC);
CREATE TABLE IF NOT EXISTS reservoir_levels (
    reservoir_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    volume REAL NOT NULL,
    capacity REAL NOT NULL,
    PRIMARY KEY (reservoir_id, ts)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

READING_FIELDS = {"ts", "value", "source", "status", "reason", "note"}
BILL_FIELDS = {"meter_id", "period_start", "period_end", "start_reading", "end_reading",
               "usage", "amount", "due_date", "status", "source", "note"}


class Storage:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)  # NAS 忙碌(如部署 build)時寫入會變慢,預設 5 秒不夠
        conn.row_factory = sqlite3.Row
        return conn

    def _query(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def _execute(self, sql: str, args: tuple = ()) -> int:
        with self._conn() as c:
            return c.execute(sql, args).lastrowid

    # 水表登記
    def meters(self) -> list[dict]:
        return self._query("SELECT * FROM meters ORDER BY position, id")

    def upsert_meter(self, mid: str, name: str, provider: str, account: str, position: int) -> None:
        self._execute(
            "INSERT INTO meters (id, name, provider, account, position) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, provider=excluded.provider, "
            "account=excluded.account, position=excluded.position",
            (mid, name, provider, account, position),
        )

    def delete_meters_except(self, keep: list[str]) -> None:
        q = ",".join("?" * len(keep)) or "''"
        with self._conn() as c:
            c.execute(f"DELETE FROM meters WHERE id NOT IN ({q})", tuple(keep))

    # 讀數
    def readings(self, meter_id: str, status: str | None = None, limit: int | None = None, desc: bool = False) -> list[dict]:
        sql, args = "SELECT * FROM readings WHERE meter_id = ?", (meter_id,)
        if status:
            sql += " AND status = ?"
            args = (*args, status)
        sql += f" ORDER BY ts {'DESC' if desc else 'ASC'}, id {'DESC' if desc else 'ASC'}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return self._query(sql, args)

    def reading(self, rid: int) -> dict | None:
        rows = self._query("SELECT * FROM readings WHERE id = ?", (rid,))
        return rows[0] if rows else None

    def neighbors(self, meter_id: str, ts: str, exclude_id: int | None = None) -> tuple[dict | None, dict | None]:
        ex = exclude_id or -1
        prev = self._query(
            "SELECT * FROM readings WHERE meter_id=? AND status='ok' AND ts <= ? AND id != ? "
            "ORDER BY ts DESC, id DESC LIMIT 1", (meter_id, ts, ex))
        nxt = self._query(
            "SELECT * FROM readings WHERE meter_id=? AND status='ok' AND ts > ? AND id != ? "
            "ORDER BY ts ASC, id ASC LIMIT 1", (meter_id, ts, ex))
        return (prev[0] if prev else None, nxt[0] if nxt else None)

    def add_reading(self, meter_id: str, ts: str, value: float, source: str,
                    status: str, reason: str = "", note: str = "") -> int:
        return self._execute(
            "INSERT INTO readings (meter_id, ts, value, source, status, reason, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (meter_id, ts, value, source, status, reason, note),
        )

    def update_reading(self, rid: int, **fields) -> None:
        self._update("readings", READING_FIELDS, rid, fields)

    def delete_reading(self, rid: int) -> None:
        self._execute("DELETE FROM readings WHERE id = ?", (rid,))

    # 帳單
    def bills(self, meter_id: str | None = None) -> list[dict]:
        if meter_id:
            return self._query("SELECT * FROM bills WHERE meter_id=? ORDER BY period_end DESC", (meter_id,))
        return self._query("SELECT * FROM bills ORDER BY period_end DESC")

    def find_bill(self, meter_id: str, period_start: str, period_end: str) -> dict | None:
        rows = self._query("SELECT * FROM bills WHERE meter_id=? AND period_start=? AND period_end=?",
                           (meter_id, period_start, period_end))
        return rows[0] if rows else None

    def add_bill(self, **fields) -> int:
        keys = [k for k in fields if k in BILL_FIELDS]
        return self._execute(
            f"INSERT INTO bills ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
            tuple(fields[k] for k in keys),
        )

    def delete_bill(self, bid: int) -> None:
        self._execute("DELETE FROM bills WHERE id = ?", (bid,))

    # 抓取紀錄
    def log_fetch(self, meter_id: str, ok: bool, duration_ms: int, message: str, bills_added: int) -> None:
        self._execute(
            "INSERT INTO fetches (meter_id, ok, duration_ms, message, bills_added) VALUES (?, ?, ?, ?, ?)",
            (meter_id, 1 if ok else 0, duration_ms, message, bills_added),
        )

    def fetches(self, meter_id: str | None = None, limit: int = 50) -> list[dict]:
        if meter_id:
            return self._query("SELECT * FROM fetches WHERE meter_id=? ORDER BY ts DESC LIMIT ?",
                               (meter_id, int(limit)))
        return self._query("SELECT * FROM fetches ORDER BY ts DESC LIMIT ?", (int(limit),))

    def last_success(self, meter_id: str) -> dict | None:
        rows = self._query("SELECT * FROM fetches WHERE meter_id=? AND ok=1 ORDER BY ts DESC LIMIT 1", (meter_id,))
        return rows[0] if rows else None

    # 設定
    def save_levels(self, rows: list[dict]) -> None:
        """水庫逐時蓄水量;同一時刻重抓就覆寫(站方可能事後修正)。"""
        with self._conn() as c:
            c.executemany(
                "INSERT OR REPLACE INTO reservoir_levels (reservoir_id, ts, volume, capacity) "
                "VALUES (:id, :ts, :volume, :capacity)", rows)

    def levels(self, reservoir_id: str, since: str, daily: bool = False) -> list[dict]:
        """daily=True 時每天只取最後一筆。"""
        pick = ("AND ts IN (SELECT MAX(ts) FROM reservoir_levels WHERE reservoir_id = ? GROUP BY substr(ts, 1, 10)) "
                if daily else "")
        args = (reservoir_id, since) + ((reservoir_id,) if daily else ())
        return self._query("SELECT ts, volume, capacity FROM reservoir_levels "
                           f"WHERE reservoir_id = ? AND ts >= ? {pick}ORDER BY ts", args)

    def get_setting(self, key: str, default=None):
        rows = self._query("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_setting(self, key: str, value) -> None:
        self._execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def _update(self, table: str, allowed: set[str], rid: int, fields: dict) -> None:
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*fields.values(), rid))
