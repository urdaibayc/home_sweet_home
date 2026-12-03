#!/usr/bin/env python3
"""Wait until the local LGTM stack is ready.

Grafana's first startup can spend a while migrating its SQLite database, so
`podman compose up -d` returning does not mean Grafana is usable yet.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
import urllib.error
import urllib.request


def http_ok(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def tcp_ok(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Wait for local LGTM readiness")
    parser.add_argument(
        "--timeout",
        type=int,
        default=int(os.getenv("LGTM_WAIT_SECONDS", "1800")),
        help="Seconds to wait (default: LGTM_WAIT_SECONDS or 1800)",
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    deadline = time.monotonic() + max(args.timeout, 1)
    attempts = 0
    while time.monotonic() < deadline:
        attempts += 1
        grafana = http_ok("http://127.0.0.1:3000/api/health")
        otlp = tcp_ok("127.0.0.1", 4318)
        prometheus = http_ok("http://127.0.0.1:9090/-/ready")
        if grafana and otlp and prometheus:
            if not args.quiet:
                print(f"LGTM ready after {attempts} checks")
            return 0
        if not args.quiet:
            print(
                f"waiting for LGTM… grafana={grafana} otlp={otlp} prometheus={prometheus}",
                flush=True,
            )
        time.sleep(5)

    print(
        f"LGTM did not become ready within {args.timeout}s. "
        "Check: make pipelines-logs",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
