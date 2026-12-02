import json
from pathlib import Path


def test_fixtures_are_valid_json() -> None:
    root = Path(__file__).resolve().parents[1] / "fixtures"
    for name in ["tenants.json", "charts.json", "corridors.json", "demo_users.json"]:
        with (root / name).open(encoding="utf-8") as handle:
            json.load(handle)


def test_fixture_tenants_have_distinct_hosts() -> None:
    root = Path(__file__).resolve().parents[1] / "fixtures"
    tenants = json.loads((root / "tenants.json").read_text(encoding="utf-8"))
    hosts = [host for tenant in tenants.values() for host in tenant["hosts"]]
    assert len(hosts) == len(set(hosts))
    assert "coyoacan.localhost" in hosts
    assert "migracion.localhost" in hosts
