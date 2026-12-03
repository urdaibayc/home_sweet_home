#!/usr/bin/env python3
"""Generate synthetic Cloudflare HTTP request logs for local pipeline tests."""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures" / "cloudflare" / "http_requests.ndjson"

HOSTS = ["coyoacan.urdaibayc.com", "migracion.urdaibayc.com"]
PATHS = ["/", "/terminal", "/portal", "/api/session/init", "/api/leads", "/static/style.css", "/health"]
METHODS = ["GET", "GET", "GET", "POST"]
COUNTRIES = ["MX", "MX", "MX", "US", "GT", "HN"]
DEVICES = ["desktop", "mobile", "mobile", "tablet", "bot"]
CACHE = ["hit", "hit", "miss", "expired", "dynamic", "bypass"]
STATUSES = [200, 200, 200, 200, 301, 404, 500]
CONTENT_TYPES = ["text/html", "application/json", "text/css", "image/svg+xml"]
USER_AGENTS = [
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
    "Mozilla/5.0 (compatible; DemoBot/1.0; +https://example.com/bot)",
]


def main() -> None:
    rng = random.Random(42)
    base = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    records = []
    for index in range(1, 41):
        host = HOSTS[index % len(HOSTS)]
        path = PATHS[index % len(PATHS)]
        method = METHODS[index % len(METHODS)]
        status = STATUSES[index % len(STATUSES)]
        cache = CACHE[index % len(CACHE)]
        country = COUNTRIES[index % len(COUNTRIES)]
        start = base + timedelta(seconds=index * 43)
        end = start + timedelta(milliseconds=rng.randint(40, 900))
        ttfb = rng.randint(8, 220)
        origin = 0 if cache == "hit" else rng.randint(20, 900)
        uri = path
        if path in {"/", "/terminal"} and index % 3 == 0:
            uri = f"{path}?utm_source=demo&utm_medium=fixture"

        record = {
            "RayID": f"{index:016x}",
            "EdgeStartTimestamp": start.isoformat().replace("+00:00", "Z"),
            "EdgeEndTimestamp": end.isoformat().replace("+00:00", "Z"),
            "EdgeTimeToFirstByteMs": ttfb,
            "EdgeColoCode": "MEX",
            "ClientIP": f"192.0.2.{index}",
            "ClientCountry": country,
            "ClientASN": 64500 + index,
            "ClientDeviceType": DEVICES[index % len(DEVICES)],
            "ClientRequestHost": host,
            "ClientRequestMethod": method,
            "ClientRequestURI": uri,
            "ClientRequestProtocol": "HTTP/2" if index % 2 else "HTTP/3",
            "ClientRequestReferer": "https://example.com/demo" if index % 4 == 0 else "",
            "ClientRequestUserAgent": USER_AGENTS[index % len(USER_AGENTS)],
            "EdgeResponseStatus": status,
            "EdgeResponseBytes": rng.randint(200, 24000),
            "EdgeResponseContentType": CONTENT_TYPES[index % len(CONTENT_TYPES)],
            "OriginResponseStatus": status if cache != "hit" else 0,
            "OriginResponseDurationMs": origin,
            "CacheCacheStatus": cache,
            "CacheResponseBytes": rng.randint(0, 18000) if cache == "hit" else 0,
            "FirewallMatchesActions": ["block"] if index % 13 == 0 else ["allow"],
            "FirewallMatchesRuleIDs": ["demo-rule-1"] if index % 13 == 0 else [],
            "SecurityLevel": "medium",
        }

        # Simulate a zone without WAF Attack Score for some records.
        if index % 11 != 0:
            record.update(
                {
                    "WAFAttackScore": rng.randint(1, 99),
                    "WAFSQLiAttackScore": rng.randint(1, 99),
                    "WAFXSSAttackScore": rng.randint(1, 99),
                    "WAFRCEAttackScore": rng.randint(1, 99),
                }
            )
        records.append(record)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(records)} records to {OUT}")


if __name__ == "__main__":
    main()
