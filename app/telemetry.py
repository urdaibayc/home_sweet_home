from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_WRITE_LOCK = threading.Lock()


def write_telemetry_batch(
    data_dir: Path,
    tenant_id: str,
    session_id: str,
    events: list[dict[str, Any]],
) -> str:
    now = datetime.now(timezone.utc)
    relative = Path("telemetry") / f"tenant={tenant_id}" / f"dt={now:%Y-%m-%d}" / f"session={session_id}.jsonl"
    path = data_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "tenant_id": tenant_id,
        "session_id": session_id,
        "received_at": now.isoformat(timespec="seconds"),
        "events": events,
    }

    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    with _WRITE_LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    return str(relative)
