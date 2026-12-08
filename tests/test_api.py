from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

BASE_DIR = Path(__file__).resolve().parents[1]
COYO = {"Host": "coyoacan.localhost"}
MIG = {"Host": "migracion.localhost"}


def make_client(tmp_path: Path, *, env: str = "local", demo_mode: bool = True) -> TestClient:
    app = create_app(
        Settings(
            env=env,
            origin_secret="test-origin-secret",
            ip_hash_secret="test-ip-secret",
            data_dir=tmp_path,
            fixtures_dir=BASE_DIR / "fixtures",
            demo_mode=demo_mode,
        )
    )
    base_url = "https://testserver" if env != "local" else "http://testserver"
    return TestClient(app, base_url=base_url)


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    return make_client(tmp_path)


def init_session(client: TestClient, headers: dict[str, str] = COYO) -> dict:
    response = client.post(
        "/api/session/init",
        headers=headers,
        json={"timezone": "America/Mexico_City", "screen": "1440x900", "language": "es-MX"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_health(client: TestClient) -> None:
    response = client.get("/health", headers=COYO)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert set(body["tenants"]) == {"coyoacan", "migracion"}


def test_tenant_landing_pages(client: TestClient) -> None:
    clinic = client.get("/", headers=COYO)
    assert clinic.status_code == 200
    assert "Consultorios Coyoacán" in clinic.text
    assert "Agendar visita por WhatsApp" in clinic.text
    assert 'href="/portal"' in clinic.text
    assert 'href="/terminal"' not in clinic.text

    ngo = client.get("/", headers=MIG)
    assert ngo.status_code == 200
    assert "Corredores de Migración" in ngo.text
    assert 'href="/portal"' in ngo.text
    assert 'href="/terminal"' not in ngo.text


def test_terminal_redirects_to_portal(client: TestClient) -> None:
    resp = client.get("/terminal", headers=COYO, follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "/portal"


def test_localhost_chooser_and_unknown_host(client: TestClient) -> None:
    chooser = client.get("/", headers={"Host": "localhost"})
    assert chooser.status_code == 200
    assert "Elige un tenant" in chooser.text

    unknown = client.get("/", headers={"Host": "unknown.localhost"})
    assert unknown.status_code == 404


def test_portal_and_static_assets(client: TestClient) -> None:
    portal = client.get("/portal", headers=COYO)
    assert portal.status_code == 200
    assert "Galería de gráficas" in portal.text
    assert client.get("/static/style.css", headers=COYO).status_code == 200
    assert client.get("/static/terminal.js", headers=COYO).status_code == 200


def test_session_init_familiarity_and_cookies(client: TestClient) -> None:
    first = client.post(
        "/api/session/init",
        headers=COYO,
        json={"timezone": "America/Mexico_City", "screen": "1440x900", "language": "es-MX"},
    )
    assert first.status_code == 200
    assert "urdaibay_vid" in first.cookies
    body = first.json()
    assert body["first_visit"] is True
    assert body["familiarity_score"] == 0
    assert body["predicted_bucket"] == "Stranger"

    second = client.post(
        "/api/session/init",
        headers=COYO,
        json={"timezone": "America/Mexico_City", "screen": "1440x900", "language": "es-MX"},
    )
    assert second.status_code == 200
    body = second.json()
    assert body["first_visit"] is False
    assert body["familiarity_score"] >= 60
    assert body["predicted_bucket"] == "Likely Returning"


def test_coc_acceptance(client: TestClient) -> None:
    first = init_session(client)
    assert first["has_read_coc"] is False

    accepted = client.post("/api/session/coc", headers=COYO, json={"accepted": True, "version": "v1"})
    assert accepted.status_code == 200
    assert accepted.json()["has_read_coc"] is True

    second = init_session(client)
    assert second["has_read_coc"] is True
    assert second["coc_version"] == "v1"


def test_demo_login_tasks_and_charts(client: TestClient) -> None:
    assert client.get("/api/tasks", headers=COYO).status_code == 401

    init_session(client)
    login = client.post("/api/demo/login", headers=COYO, json={"email": "demo@coyoacan.example"})
    assert login.status_code == 200
    assert login.json()["user"]["display_name"] == "Dra. Demo"

    tasks = client.get("/api/tasks", headers=COYO)
    assert tasks.status_code == 200
    assert len(tasks.json()["tasks"]) == 3

    charts = client.get("/api/charts", headers=COYO)
    assert charts.status_code == 200
    assert len(charts.json()["charts"]) == 4


def test_migration_charts_include_corridors(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    init_session(client, MIG)
    client.post("/api/demo/login", headers=MIG, json={"email": "demo@migracion.example"})
    charts = client.get("/api/charts", headers=MIG)
    assert charts.status_code == 200
    ids = {chart["id"] for chart in charts.json()["charts"]}
    assert "corridors" in ids
    assert "reach_by_platform" in ids


def test_lead_requires_consent_and_persists(client: TestClient) -> None:
    base = {"name": "Demo Lead", "email": "lead@example.com", "consent": False}
    rejected = client.post("/api/leads", headers=COYO, json=base)
    assert rejected.status_code == 422

    accepted = client.post(
        "/api/leads",
        headers=COYO,
        json={
            **base,
            "consent": True,
            "phone": "+525500000000",
            "message": "Hola",
            "utm": {"utm_source": "test", "utm_medium": "unit"},
        },
    )
    assert accepted.status_code == 201
    lead_id = accepted.json()["lead_id"]
    assert lead_id.startswith("lead_")

    store = client.app.state.store
    assert store.count_leads("coyoacan") == 1


def test_telemetry_redacts_blocked_keys(client: TestClient, tmp_path: Path) -> None:
    session = init_session(client)
    response = client.post(
        "/api/telemetry",
        headers=COYO,
        json={
            "session_id": session["session_id"],
            "events": [
                {"type": "click", "x": 10, "y": 20, "value": "do-not-store", "password": "secret"},
                {"type": "key_type", "key_type": "printable"},
            ],
        },
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["event_count"] == 2
    path = tmp_path / body["path"]
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "do-not-store" not in text
    assert "password" not in text
    assert "key_type" in text

    store = client.app.state.store
    assert store.count_telemetry_batches(session["session_id"]) == 1


def test_production_requires_origin_secret(tmp_path: Path) -> None:
    client = make_client(tmp_path, env="production")
    assert client.get("/", headers=COYO).status_code == 403
    assert client.get("/", headers={**COYO, "X-Origin-Secret": "test-origin-secret"}).status_code == 200
    assert client.get("/health", headers=COYO).status_code == 200


def test_demo_login_disabled_when_demo_mode_off(tmp_path: Path) -> None:
    client = make_client(tmp_path, env="production", demo_mode=False)
    headers = {**COYO, "X-Origin-Secret": "test-origin-secret"}
    client.post(
        "/api/session/init",
        headers=headers,
        json={"timezone": "America/Mexico_City", "screen": "1x1", "language": "es-MX"},
    )
    response = client.post("/api/demo/login", headers=headers, json={"email": "demo@coyoacan.example"})
    assert response.status_code == 404


def test_production_demo_login_allows_only_seeded_users(tmp_path: Path) -> None:
    client = make_client(tmp_path, env="production", demo_mode=True)
    headers = {"Host": "home-sweet-home.run.app", "X-Origin-Secret": "test-origin-secret", "X-Forwarded-Host": "coyoacan.urdaibayc.com"}
    init = client.post(
        "/api/session/init",
        headers=headers,
        json={"timezone": "America/Mexico_City", "screen": "1x1", "language": "es-MX"},
    )
    assert init.status_code == 200
    assert init.json()["demo_mode"] is True

    rejected = client.post("/api/demo/login", headers=headers, json={"email": "stranger@example.com"})
    assert rejected.status_code == 403

    allowed = client.post("/api/demo/login", headers=headers, json={"email": "demo@coyoacan.example"})
    assert allowed.status_code == 200
    assert allowed.json()["user"]["display_name"] == "Dra. Demo"

    tasks = client.get("/api/tasks", headers=headers)
    assert tasks.status_code == 200
    assert len(tasks.json()["tasks"]) == 3


def test_production_forwarded_host_requires_origin_secret(tmp_path: Path) -> None:
    client = make_client(tmp_path, env="production", demo_mode=True)
    untrusted = client.get("/", headers={"Host": "home-sweet-home.run.app", "X-Forwarded-Host": "migracion.urdaibayc.com"})
    assert untrusted.status_code == 403

    trusted = client.get(
        "/",
        headers={
            "Host": "home-sweet-home.run.app",
            "X-Forwarded-Host": "migracion.urdaibayc.com",
            "X-Origin-Secret": "test-origin-secret",
        },
    )
    assert trusted.status_code == 200
    assert "Corredores de Migración" in trusted.text
    assert 'name="robots" content="noindex, nofollow"' in trusted.text
