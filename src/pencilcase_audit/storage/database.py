"""SQLite 数据库连接与表结构管理。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'other',
    billing_cycle TEXT NOT NULL DEFAULT 'monthly',
    amount TEXT,
    currency TEXT NOT NULL DEFAULT 'CNY',
    weekly_uses REAL NOT NULL DEFAULT 0.0,
    config_hours REAL NOT NULL DEFAULT 0.0,
    work_hours REAL NOT NULL DEFAULT 0.0,
    tags_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    notes TEXT NOT NULL DEFAULT '',
    purchase_date TEXT,
    next_renewal_date TEXT,
    auto_renew INTEGER NOT NULL DEFAULT 0,
    expected_lifespan_months INTEGER NOT NULL DEFAULT 36,
    is_essential INTEGER NOT NULL DEFAULT 0,
    is_irreplaceable INTEGER NOT NULL DEFAULT 0,
    bundle_group TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scanned_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS git_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analyzed_at TEXT NOT NULL,
    window_days INTEGER NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    index_score INTEGER NOT NULL,
    rank_title TEXT NOT NULL,
    monthly_recurring_cny TEXT NOT NULL,
    annual_recurring_cny TEXT NOT NULL,
    annual_saveable_cny TEXT NOT NULL,
    tool_count INTEGER NOT NULL,
    active_paid_count INTEGER NOT NULL,
    idle_count INTEGER NOT NULL,
    roast_level TEXT NOT NULL DEFAULT 'normal',
    summary_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""


class Database:
    """轻量 SQLite 封装，支持隔离数据库实例与 WAL 模式。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)
