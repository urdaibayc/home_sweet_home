from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

EMULATOR = os.getenv("FIRESTORE_EMULATOR_HOST")

pytestmark = pytest.mark.skipif(
    not EMULATOR,
    reason="FIRESTORE_EMULATOR_HOST is not set",
)


def test_firestore_app_smoke(tmp_path: Path) -> None:
    settings = Settings(
        env="production",
        origin_secret="test-origin",
        ip_hash_secret="test-ip",
        data_dir=tmp_path,
        fixtures_dir=Path(__file__).resolve().parents[1] / "fixtures",
        demo_mode=False,
        firestore_project=os.getenv("FIRESTORE_PROJECT", "test-project"),
    )
    app = create_app(settings)
    client = TestClient(app)
    headers = {"Host": "coyoacan.localhost", "X-Origin-Secret": "test-origin"}

    assert client.get("/health", headers={"Host": "coyoacan.localhost"}).status_code == 200
    assert client.get("/", headers=headers).status_code == 200

    session = client.post(
        "/api/session/init",
        headers=headers,
        json={"timezone": "America/Mexico_City", "screen": "1440x900", "language": "es-MX"},
    )
    assert session.status_code == 200
    assert session.json()["familiarity_score"] == 0

    email = f"firestore-{uuid.uuid4().hex[:12]}@example.com"
    lead = client.post(
        "/api/leads",
        headers=headers,
        json={"name": "Firestore Test", "email": email, "consent": True},
    )
    assert lead.status_code == 201
    assert app.state.store.count_leads("coyoacan") >= 1
    assert len(app.state.store.get_tasks("coyoacan")) == 3
    assert app.state.store.ping() is True
