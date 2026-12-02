from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Settings


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_fixtures(settings: Settings) -> dict[str, Any]:
    root = settings.fixtures_dir
    tenants = _read_json(root / "tenants.json")
    charts = _read_json(root / "charts.json")
    corridors = _read_json(root / "corridors.json")
    demo_users = _read_json(root / "demo_users.json")

    required_tenant_keys = {
        "id",
        "name",
        "hosts",
        "theme",
        "greeting",
        "landing",
        "rooms",
        "tasks",
    }
    for tenant_id, tenant in tenants.items():
        missing = required_tenant_keys - set(tenant)
        if missing:
            raise ValueError(f"Tenant {tenant_id!r} is missing keys: {sorted(missing)}")
        if tenant["id"] != tenant_id:
            raise ValueError(f"Tenant key {tenant_id!r} does not match id {tenant['id']!r}")

    return {
        "tenants": tenants,
        "charts": charts,
        "corridors": corridors,
        "demo_users": demo_users,
    }
