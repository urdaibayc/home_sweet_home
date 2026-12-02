"""Adapter boundaries for future integrations.

The local MVP uses SQLite and local disk. These protocols describe the seams
where Firestore, GCS, BigQuery, auth providers, and Neo4j will plug in later.
"""

from __future__ import annotations

from typing import Any, Protocol


class SessionStore(Protocol):
    def get_session(self, session_id: str) -> dict[str, Any] | None: ...

    def create_session(self, *args: Any, **kwargs: Any) -> dict[str, Any]: ...


class TelemetrySink(Protocol):
    def write(self, tenant_id: str, session_id: str, events: list[dict[str, Any]]) -> str: ...


class LeadStore(Protocol):
    def add_lead(self, **kwargs: Any) -> str: ...


class AuthProvider(Protocol):
    def login(self, tenant_id: str, email: str) -> dict[str, Any] | None: ...


class AnalyticsProvider(Protocol):
    def charts(self, tenant_id: str) -> list[dict[str, Any]]: ...


class GraphProvider(Protocol):
    def corridors(self, tenant_id: str) -> list[dict[str, Any]]: ...
