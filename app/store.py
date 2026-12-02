from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS visitor_profiles (
    visitor_id TEXT PRIMARY KEY,
    ip_hash TEXT NOT NULL,
    headers_hash TEXT NOT NULL,
    country TEXT NOT NULL,
    city TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    visits INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    visitor_id TEXT NOT NULL,
    user_id TEXT,
    authenticated INTEGER NOT NULL DEFAULT 0,
    has_read_coc INTEGER NOT NULL DEFAULT 0,
    coc_version TEXT,
    coc_accepted_at TEXT,
    familiarity_score INTEGER NOT NULL DEFAULT 0,
    predicted_bucket TEXT NOT NULL,
    entry_choice TEXT,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    email TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, email)
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    title TEXT NOT NULL,
    progress_current INTEGER NOT NULL,
    progress_total INTEGER NOT NULL,
    status TEXT NOT NULL,
    sort_order INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS leads (
    lead_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    phone TEXT,
    message TEXT,
    consent INTEGER NOT NULL,
    utm_source TEXT,
    utm_medium TEXT,
    utm_campaign TEXT,
    utm_content TEXT,
    utm_term TEXT,
    session_id TEXT,
    ip_hash TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry_batches (
    batch_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    path TEXT NOT NULL,
    event_count INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_tenant ON sessions(tenant_id);
CREATE INDEX IF NOT EXISTS idx_tasks_tenant ON tasks(tenant_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_leads_tenant ON leads(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_telemetry_session ON telemetry_batches(session_id);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init(self, tenants: dict[str, Any], demo_users: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

        for tenant_id, tenant in tenants.items():
            for index, task in enumerate(tenant.get("tasks", [])):
                self.upsert_task(
                    task_id=task["id"],
                    tenant_id=tenant_id,
                    title=task["title"],
                    current=int(task["current"]),
                    total=int(task["total"]),
                    sort_order=index,
                )

        for user in demo_users:
            self.upsert_user(
                tenant_id=user["tenant_id"],
                email=user["email"],
                display_name=user["display_name"],
                role=user.get("role", "member"),
            )

    # --- demo users -----------------------------------------------------
    def upsert_user(self, tenant_id: str, email: str, display_name: str, role: str) -> dict[str, Any]:
        import uuid

        user_id = f"user_{uuid.uuid5(uuid.NAMESPACE_URL, f'{tenant_id}:{email}').hex[:16]}"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, tenant_id, email, display_name, role, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, email) DO UPDATE SET
                    display_name = excluded.display_name,
                    role = excluded.role
                """,
                (user_id, tenant_id, email.lower(), display_name, role, utc_now()),
            )
        return self.get_user_by_email(tenant_id, email)  # type: ignore[return-value]

    def get_user_by_email(self, tenant_id: str, email: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE tenant_id = ? AND email = ?",
                (tenant_id, email.lower()),
            ).fetchone()
        return dict(row) if row else None

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    # --- tasks ----------------------------------------------------------
    def upsert_task(
        self,
        task_id: str,
        tenant_id: str,
        title: str,
        current: int,
        total: int,
        sort_order: int,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (task_id, tenant_id, title, progress_current, progress_total, status, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    tenant_id = excluded.tenant_id,
                    title = excluded.title,
                    progress_total = excluded.progress_total,
                    sort_order = excluded.sort_order
                """,
                (
                    task_id,
                    tenant_id,
                    title,
                    current,
                    total,
                    "done" if total > 0 and current >= total else "pending",
                    sort_order,
                ),
            )

    def get_tasks(self, tenant_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE tenant_id = ? ORDER BY sort_order, title",
                (tenant_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # --- visitor profiles ----------------------------------------------
    def get_visitor(self, visitor_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM visitor_profiles WHERE visitor_id = ?", (visitor_id,)
            ).fetchone()
        return dict(row) if row else None

    def upsert_visitor(
        self,
        visitor_id: str,
        ip_hash: str,
        headers_hash: str,
        country: str,
        city: str,
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT visitor_id FROM visitor_profiles WHERE visitor_id = ?", (visitor_id,)
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE visitor_profiles
                       SET ip_hash = ?, headers_hash = ?, country = ?, city = ?,
                           last_seen = ?, visits = visits + 1
                     WHERE visitor_id = ?
                    """,
                    (ip_hash, headers_hash, country, city, now, visitor_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO visitor_profiles
                        (visitor_id, ip_hash, headers_hash, country, city, first_seen, last_seen, visits)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (visitor_id, ip_hash, headers_hash, country, city, now, now),
                )

    # --- sessions -------------------------------------------------------
    def create_session(
        self,
        session_id: str,
        tenant_id: str,
        visitor_id: str,
        familiarity_score: int,
        predicted_bucket: str,
        entry_choice: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions
                    (session_id, tenant_id, visitor_id, familiarity_score, predicted_bucket,
                     entry_choice, created_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    tenant_id,
                    visitor_id,
                    familiarity_score,
                    predicted_bucket,
                    entry_choice,
                    now,
                    now,
                ),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def touch_session(self, session_id: str, familiarity_score: int, predicted_bucket: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE sessions
                   SET familiarity_score = ?, predicted_bucket = ?, last_seen_at = ?
                 WHERE session_id = ?
                """,
                (familiarity_score, predicted_bucket, utc_now(), session_id),
            )

    def set_session_entry(self, session_id: str, entry_choice: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE sessions SET entry_choice = ?, last_seen_at = ? WHERE session_id = ?",
                (entry_choice, utc_now(), session_id),
            )

    def authenticate_session(self, session_id: str, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE sessions
                   SET user_id = ?, authenticated = 1, last_seen_at = ?
                 WHERE session_id = ?
                """,
                (user_id, utc_now(), session_id),
            )

    def accept_coc(self, session_id: str, version: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE sessions
                   SET has_read_coc = 1, coc_version = ?, coc_accepted_at = ?, last_seen_at = ?
                 WHERE session_id = ?
                """,
                (version, utc_now(), utc_now(), session_id),
            )

    # --- leads ----------------------------------------------------------
    def add_lead(self, **kwargs: Any) -> str:
        import uuid

        lead_id = f"lead_{uuid.uuid4().hex[:16]}"
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO leads
                    (lead_id, tenant_id, name, email, phone, message, consent,
                     utm_source, utm_medium, utm_campaign, utm_content, utm_term,
                     session_id, ip_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lead_id,
                    kwargs["tenant_id"],
                    kwargs["name"],
                    kwargs["email"],
                    kwargs.get("phone"),
                    kwargs.get("message"),
                    int(kwargs["consent"]),
                    kwargs.get("utm_source"),
                    kwargs.get("utm_medium"),
                    kwargs.get("utm_campaign"),
                    kwargs.get("utm_content"),
                    kwargs.get("utm_term"),
                    kwargs.get("session_id"),
                    kwargs.get("ip_hash"),
                    utc_now(),
                ),
            )
        return lead_id

    def count_leads(self, tenant_id: str) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM leads WHERE tenant_id = ?", (tenant_id,)).fetchone()
        return int(row["n"])

    # --- telemetry ------------------------------------------------------
    def add_telemetry_batch(
        self, batch_id: str, session_id: str, tenant_id: str, path: str, event_count: int
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_batches (batch_id, session_id, tenant_id, path, event_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (batch_id, session_id, tenant_id, path, event_count, utc_now()),
            )

    def count_telemetry_batches(self, session_id: str) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM telemetry_batches WHERE session_id = ?", (session_id,)
            ).fetchone()
        return int(row["n"])

    def ping(self) -> bool:
        try:
            with self.connect() as conn:
                conn.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False
