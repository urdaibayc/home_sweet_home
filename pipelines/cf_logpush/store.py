"""SQLite storage for normalized Cloudflare HTTP request logs."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .schema import CF_FIELDS, sqlite_ddl


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CfStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init(self) -> None:
        with self.connect() as conn:
            conn.executescript(sqlite_ddl())

    def start_run(self, source_file: str) -> str:
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO cf_ingest_runs (run_id, source_file, started_at, status) VALUES (?, ?, ?, ?)",
                (run_id, source_file, utc_now(), "running"),
            )
        return run_id

    def finish_run(
        self,
        run_id: str,
        *,
        total: int,
        inserted: int,
        duplicates: int,
        errors: int,
        status: str,
        error_text: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE cf_ingest_runs
                   SET finished_at = ?, total_records = ?, inserted = ?, duplicates = ?,
                       errors = ?, status = ?, error_text = ?
                 WHERE run_id = ?
                """,
                (utc_now(), total, inserted, duplicates, errors, status, error_text, run_id),
            )

    def insert_records(self, records: list[dict[str, Any]], source_file: str) -> tuple[int, int]:
        if not records:
            return 0, 0
        columns = ["ray_id"] + [
            field.column
            for field in CF_FIELDS
            if field.column not in {"ray_id", "client_ip"}
        ]
        columns.extend(["client_ip_hash", "ingested_at", "source_file"])
        placeholders = ", ".join("?" for _ in columns)
        column_sql = ", ".join(columns)
        now = utc_now()

        rows = []
        for record in records:
            rows.append(
                tuple(record.get(column) for column in columns[:-3])
                + (record.get("client_ip_hash"), now, source_file)
            )

        with self.connect() as conn:
            before = conn.total_changes
            conn.executemany(
                f"INSERT INTO cf_http_requests ({column_sql}) VALUES ({placeholders}) "
                "ON CONFLICT(ray_id) DO NOTHING",
                rows,
            )
            inserted = conn.total_changes - before
        duplicates = len(records) - inserted
        return inserted, duplicates

    def count_requests(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM cf_http_requests").fetchone()
        return int(row["n"])

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM cf_ingest_runs WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_run(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM cf_ingest_runs ORDER BY started_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None
