#!/usr/bin/env python3
"""Run the local app on a dual-stack socket.

`*.localhost` resolves to ::1 on many Linux systems while uvicorn's default
0.0.0.0 bind is IPv4-only. This entrypoint creates a dual-stack socket when the
platform supports it, so both `coyoacan.localhost` and `127.0.0.1` work.
"""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn


def main() -> None:
    host = os.getenv("HOST", "::")
    port = int(os.getenv("PORT", "8080"))

    config = uvicorn.Config(
        "app.asgi:app",
        host=host,
        port=port,
        log_level=os.getenv("LOG_LEVEL", "info"),
        proxy_headers=True,
    )
    server = uvicorn.Server(config)

    try:
        sock = socket.create_server(
            (host, port),
            family=socket.AF_INET6,
            backlog=2048,
            dualstack_ipv6=True,
        )
    except (OSError, ValueError):
        sock = socket.create_server(("0.0.0.0", port), backlog=2048)

    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
