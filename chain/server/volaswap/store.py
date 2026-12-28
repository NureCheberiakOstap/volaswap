"""База SQLite: звіти прогнозів, завдання й журнал оракула, проіндексовані події."""
import json
import sqlite3
import threading
import time
from pathlib import Path

from eth_utils import keccak

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (hash TEXT PRIMARY KEY, body TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS jobs (
    period INTEGER PRIMARY KEY, input_hash TEXT NOT NULL, forecast_id INTEGER,
    submit_tx TEXT, apply_tx TEXT, status TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY, time REAL NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS events (
    block INTEGER NOT NULL, position INTEGER NOT NULL, tx TEXT NOT NULL, time INTEGER NOT NULL,
    contract TEXT NOT NULL, name TEXT NOT NULL, args TEXT NOT NULL, PRIMARY KEY (block, position)) STRICT;
CREATE INDEX IF NOT EXISTS events_name ON events (name, block);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
"""


def hash_of(body: str) -> str:
    """Той самий хеш, що й у контракті: keccak256 тексту звіту в UTF-8."""
    return "0x" + keccak(text=body).hex()


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)

    def run(self, sql: str, *args) -> list[dict]:
        with self.lock, self.db:
            return [dict(row) for row in self.db.execute(sql, args).fetchall()]

    # --- Звіти ---

    def put_report(self, report: dict) -> str:
        body = json.dumps(report, ensure_ascii=False, indent=2)
        digest = hash_of(body)
        self.run("INSERT OR IGNORE INTO reports VALUES (?, ?)", digest, body)
        return digest

    def report(self, digest: str) -> str | None:
        rows = self.run("SELECT body FROM reports WHERE hash = ?", digest)
        return rows[0]["body"] if rows else None

    # --- Завдання оракула: одна година – один запис ---

    def job(self, period: int) -> dict | None:
        rows = self.run("SELECT * FROM jobs WHERE period = ?", period)
        return rows[0] if rows else None

    def open_jobs(self) -> list[dict]:
        return self.run("SELECT * FROM jobs WHERE status IN ('created', 'submitted') ORDER BY period")

    def create_job(self, period: int, input_hash: str) -> bool:
        """False, якщо завдання на цю годину вже існує."""
        with self.lock, self.db:
            cursor = self.db.execute("INSERT OR IGNORE INTO jobs (period, input_hash, status) VALUES (?, ?, 'created')", (period, input_hash))
            return cursor.rowcount == 1

    def update_job(self, period: int, **values) -> None:
        columns = ", ".join(f"{name} = ?" for name in values)
        self.run(f"UPDATE jobs SET {columns} WHERE period = ?", *values.values(), period)

    # --- Журнал і стан ---

    def log(self, message: str, level: str = "info") -> None:
        print(f"{time.strftime('%H:%M:%S')} {level:5} {message}", flush=True)
        self.run("INSERT INTO journal (time, level, message) VALUES (?, ?, ?)", time.time(), level, message)

    def journal(self, limit: int) -> list[dict]:
        return self.run("SELECT * FROM journal ORDER BY id DESC LIMIT ?", limit)

    def get_state(self, key: str) -> str | None:
        rows = self.run("SELECT value FROM state WHERE key = ?", key)
        return rows[0]["value"] if rows else None

    def set_state(self, key: str, value) -> None:
        self.run("INSERT OR REPLACE INTO state VALUES (?, ?)", key, str(value))

    def bind(self, deployment: str) -> None:
        """Після нового розгортання старі події, завдання й журнал не мають змісту. Звіти лишаються."""
        if self.get_state("deployment") == deployment:
            return
        for table in ("jobs", "events", "journal", "state"):
            self.run(f"DELETE FROM {table}")
        self.set_state("deployment", deployment)
