"""SQLite persistence for Space Cleaner: scan cache, cleanup history, and settings."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterator


def get_app_data_dir() -> Path:
    """Return the local app data directory for Space Cleaner."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / "SpaceCleaner"
    d.mkdir(parents=True, exist_ok=True)
    return d


DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "dark",
    "exclusions": [],
    "default_delete_mode": "recycle",
    "large_file_threshold_mb": 100,
    "recent_days": 2,
    "recent_min_mb": 100,
}


class Database:
    """Thread-safe SQLite wrapper for Space Cleaner."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            db_path = get_app_data_dir() / "space_cleaner.db"
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cleanup_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    category TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    items_count INTEGER NOT NULL,
                    bytes_requested INTEGER NOT NULL,
                    bytes_freed INTEGER NOT NULL,
                    skipped_count INTEGER NOT NULL,
                    before_free_bytes INTEGER NOT NULL,
                    after_free_bytes INTEGER NOT NULL,
                    details_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_cache (
                    root_path TEXT PRIMARY KEY,
                    timestamp REAL NOT NULL,
                    total_size INTEGER NOT NULL,
                    total_files INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS summary_stats (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    # --- Settings ---
    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            for row in rows:
                try:
                    result[row["key"]] = json.loads(row["value"])
                except json.JSONDecodeError:
                    result[row["key"]] = row["value"]
        return result

    def save_settings(self, settings: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            for k, v in settings.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, json.dumps(v)),
                )

    # --- Cleanup History ---
    def add_cleanup_record(
        self,
        *,
        category: str,
        mode: str,
        items_count: int,
        bytes_requested: int,
        bytes_freed: int,
        skipped_count: int,
        before_free_bytes: int,
        after_free_bytes: int,
        details: dict[str, Any],
    ) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO cleanup_history (
                    timestamp, category, mode, items_count,
                    bytes_requested, bytes_freed, skipped_count,
                    before_free_bytes, after_free_bytes, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    category,
                    mode,
                    items_count,
                    bytes_requested,
                    bytes_freed,
                    skipped_count,
                    before_free_bytes,
                    after_free_bytes,
                    json.dumps(details),
                ),
            )
            return int(cur.lastrowid or 0)

    def get_cleanup_history(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cleanup_history ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d.pop("details_json", "{}"))
                except json.JSONDecodeError:
                    d["details"] = {}
                out.append(d)
            return out

    def get_total_freed_bytes(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COALESCE(SUM(bytes_freed), 0) AS total FROM cleanup_history").fetchone()
            return int(row["total"]) if row else 0

    # --- Scan Cache ---
    def save_scan_cache(
        self,
        root_path: str,
        total_size: int,
        total_files: int,
        payload: dict[str, Any],
    ) -> None:
        key = os.path.normpath(root_path).lower()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scan_cache (root_path, timestamp, total_size, total_files, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(root_path) DO UPDATE SET
                    timestamp = excluded.timestamp,
                    total_size = excluded.total_size,
                    total_files = excluded.total_files,
                    payload_json = excluded.payload_json
                """,
                (key, time.time(), total_size, total_files, json.dumps(payload)),
            )

    def load_scan_cache(self, root_path: str) -> dict[str, Any] | None:
        key = os.path.normpath(root_path).lower()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT timestamp, total_size, total_files, payload_json FROM scan_cache WHERE root_path = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            try:
                payload = json.loads(row["payload_json"])
            except json.JSONDecodeError:
                return None
            return {
                "timestamp": row["timestamp"],
                "total_size": row["total_size"],
                "total_files": row["total_files"],
                "payload": payload,
            }

    # --- Dashboard summary stats ---
    def set_summary_stat(self, key: str, value: Any) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO summary_stats (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), time.time()),
            )

    def get_summary_stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value, updated_at FROM summary_stats").fetchall()
            out: dict[str, Any] = {}
            for r in rows:
                try:
                    out[r["key"]] = {
                        "value": json.loads(r["value"]),
                        "updated_at": r["updated_at"],
                    }
                except json.JSONDecodeError:
                    pass
            return out
