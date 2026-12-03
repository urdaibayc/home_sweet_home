#!/usr/bin/env python3
"""Seed SQLite from the JSON fixtures.

The app also seeds on startup; this script is useful for inspecting the DB or
re-seeding explicitly.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.fixtures import load_fixtures
from app.store import Store


def main() -> None:
    settings = Settings.from_env()
    fixtures = load_fixtures(settings)
    store = Store(settings.resolved_database_url)
    store.init(fixtures["tenants"], fixtures["demo_users"])
    print("Seeded database")
    for tenant_id in fixtures["tenants"]:
        print(f"  {tenant_id}: {len(store.get_tasks(tenant_id))} tasks")


if __name__ == "__main__":
    main()
