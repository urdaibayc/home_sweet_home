from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FirestoreStore:
    """Firestore Native implementation for the Cloud Run deployment."""

    def __init__(self, project: str):
        self.project = project
        self.client = firestore.Client(project=project)

    # --- helpers --------------------------------------------------------
    def _doc(self, collection: str, document_id: str) -> dict[str, Any] | None:
        snapshot = self.client.collection(collection).document(document_id).get()
        return snapshot.to_dict() if snapshot.exists else None

    def _user_id(self, tenant_id: str, email: str) -> str:
        return f"user_{uuid.uuid5(uuid.NAMESPACE_URL, f'{tenant_id}:{email.lower()}').hex[:16]}"

    # --- init / seed ----------------------------------------------------
    def init(self, tenants: dict[str, Any], demo_users: list[dict[str, Any]]) -> None:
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

    # --- users ----------------------------------------------------------
    def upsert_user(self, tenant_id: str, email: str, display_name: str, role: str) -> dict[str, Any]:
        email = email.lower()
        user_id = self._user_id(tenant_id, email)
        ref = self.client.collection("users").document(user_id)
        snapshot = ref.get()
        data = {
            "user_id": user_id,
            "tenant_id": tenant_id,
            "email": email,
            "display_name": display_name,
            "role": role,
            "created_at": utc_now(),
        }
        if snapshot.exists:
            current = snapshot.to_dict() or {}
            updates = {}
            if current.get("display_name") != display_name:
                updates["display_name"] = display_name
            if current.get("role") != role:
                updates["role"] = role
            if updates:
                ref.update(updates)
                current.update(updates)
            return current
        ref.set(data)
        return data

    def get_user_by_email(self, tenant_id: str, email: str) -> dict[str, Any] | None:
        data = self._doc("users", self._user_id(tenant_id, email))
        if not data:
            return None
        return data if data.get("tenant_id") == tenant_id and data.get("email") == email.lower() else None

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        return self._doc("users", user_id)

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
        ref = self.client.collection("tasks").document(task_id)
        snapshot = ref.get()
        status = "done" if total > 0 and current >= total else "pending"
        if snapshot.exists:
            data = snapshot.to_dict() or {}
            updates = {}
            if data.get("tenant_id") != tenant_id:
                updates["tenant_id"] = tenant_id
            if data.get("title") != title:
                updates["title"] = title
            if data.get("progress_total") != total:
                updates["progress_total"] = total
            if data.get("sort_order") != sort_order:
                updates["sort_order"] = sort_order
            if updates:
                ref.update(updates)
            return
        ref.set(
            {
                "task_id": task_id,
                "tenant_id": tenant_id,
                "title": title,
                "progress_current": current,
                "progress_total": total,
                "status": status,
                "sort_order": sort_order,
            }
        )

    def get_tasks(self, tenant_id: str) -> list[dict[str, Any]]:
        docs = self.client.collection("tasks").where(filter=FieldFilter("tenant_id", "==", tenant_id)).stream()
        tasks = [doc.to_dict() for doc in docs]
        return sorted(tasks, key=lambda item: (item.get("sort_order", 0), item.get("title", "")))

    # --- visitor profiles ----------------------------------------------
    def get_visitor(self, visitor_id: str) -> dict[str, Any] | None:
        return self._doc("visitor_profiles", visitor_id)

    def upsert_visitor(
        self,
        visitor_id: str,
        ip_hash: str,
        headers_hash: str,
        country: str,
        city: str,
    ) -> None:
        ref = self.client.collection("visitor_profiles").document(visitor_id)
        snapshot = ref.get()
        now = utc_now()
        if snapshot.exists:
            data = snapshot.to_dict() or {}
            ref.update(
                {
                    "ip_hash": ip_hash,
                    "headers_hash": headers_hash,
                    "country": country,
                    "city": city,
                    "last_seen": now,
                    "visits": int(data.get("visits", 1)) + 1,
                }
            )
            return
        ref.set(
            {
                "visitor_id": visitor_id,
                "ip_hash": ip_hash,
                "headers_hash": headers_hash,
                "country": country,
                "city": city,
                "first_seen": now,
                "last_seen": now,
                "visits": 1,
            }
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
        data = {
            "session_id": session_id,
            "tenant_id": tenant_id,
            "visitor_id": visitor_id,
            "user_id": None,
            "authenticated": False,
            "has_read_coc": False,
            "coc_version": None,
            "coc_accepted_at": None,
            "familiarity_score": familiarity_score,
            "predicted_bucket": predicted_bucket,
            "entry_choice": entry_choice,
            "created_at": now,
            "last_seen_at": now,
        }
        self.client.collection("sessions").document(session_id).set(data)
        return data

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        return self._doc("sessions", session_id)

    def touch_session(self, session_id: str, familiarity_score: int, predicted_bucket: str) -> None:
        self.client.collection("sessions").document(session_id).update(
            {
                "familiarity_score": familiarity_score,
                "predicted_bucket": predicted_bucket,
                "last_seen_at": utc_now(),
            }
        )

    def set_session_entry(self, session_id: str, entry_choice: str) -> None:
        self.client.collection("sessions").document(session_id).update(
            {"entry_choice": entry_choice, "last_seen_at": utc_now()}
        )

    def authenticate_session(self, session_id: str, user_id: str) -> None:
        self.client.collection("sessions").document(session_id).update(
            {"user_id": user_id, "authenticated": True, "last_seen_at": utc_now()}
        )

    def accept_coc(self, session_id: str, version: str) -> None:
        now = utc_now()
        self.client.collection("sessions").document(session_id).update(
            {
                "has_read_coc": True,
                "coc_version": version,
                "coc_accepted_at": now,
                "last_seen_at": now,
            }
        )

    # --- leads ----------------------------------------------------------
    def add_lead(self, **kwargs: Any) -> str:
        lead_id = f"lead_{uuid.uuid4().hex[:16]}"
        data = {
            "lead_id": lead_id,
            "tenant_id": kwargs["tenant_id"],
            "name": kwargs["name"],
            "email": kwargs["email"],
            "phone": kwargs.get("phone"),
            "message": kwargs.get("message"),
            "consent": int(kwargs["consent"]),
            "utm_source": kwargs.get("utm_source"),
            "utm_medium": kwargs.get("utm_medium"),
            "utm_campaign": kwargs.get("utm_campaign"),
            "utm_content": kwargs.get("utm_content"),
            "utm_term": kwargs.get("utm_term"),
            "session_id": kwargs.get("session_id"),
            "ip_hash": kwargs.get("ip_hash"),
            "created_at": utc_now(),
        }
        self.client.collection("leads").document(lead_id).set(data)
        return lead_id

    def count_leads(self, tenant_id: str) -> int:
        query = self.client.collection("leads").where(filter=FieldFilter("tenant_id", "==", tenant_id))
        return int(query.count().get()[0][0].value)

    # --- telemetry metadata --------------------------------------------
    def add_telemetry_batch(
        self, batch_id: str, session_id: str, tenant_id: str, path: str, event_count: int
    ) -> None:
        self.client.collection("telemetry_batches").document(batch_id).set(
            {
                "batch_id": batch_id,
                "session_id": session_id,
                "tenant_id": tenant_id,
                "path": path,
                "event_count": event_count,
                "created_at": utc_now(),
            }
        )

    def count_telemetry_batches(self, session_id: str) -> int:
        query = self.client.collection("telemetry_batches").where(filter=FieldFilter("session_id", "==", session_id))
        return int(query.count().get()[0][0].value)

    def ping(self) -> bool:
        try:
            next(iter(self.client.collections()), None)
            return True
        except Exception:
            return False
