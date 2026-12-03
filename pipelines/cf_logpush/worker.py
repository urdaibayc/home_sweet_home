"""Local Cloudflare Logpush ingestion worker.

Examples:
    python -m cf_logpush.worker --once /inbox/http_requests.ndjson
    python -m cf_logpush.worker --watch /inbox --interval 10
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from opentelemetry.trace import Status, StatusCode

from .otel import Telemetry
from .parser import make_ip_hasher, parse_file
from .store import CfStore

LOG = logging.getLogger("cf_logpush.worker")
SUPPORTED_SUFFIXES = {".ndjson", ".json", ".jsonl", ".gz"}


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class WorkerSettings:
    db_path: Path
    ip_hash_secret: str
    strict: bool
    otel_endpoint: str
    otel_disabled: bool
    service_name: str
    watch_interval: int
    otlp_wait_seconds: int

    @classmethod
    def from_env(cls) -> "WorkerSettings":
        return cls(
            db_path=Path(os.getenv("CF_DB", "data/cf.sqlite3")).resolve(),
            ip_hash_secret=os.getenv("CF_IP_HASH_SECRET", "dev-cf-ip-hash-change-me"),
            strict=env_bool("CF_STRICT", False),
            otel_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318"),
            otel_disabled=env_bool("OTEL_SDK_DISABLED", False),
            service_name=os.getenv("OTEL_SERVICE_NAME", "cf-logpush-worker"),
            watch_interval=int(os.getenv("CF_WATCH_INTERVAL", "10")),
            otlp_wait_seconds=int(os.getenv("CF_OTLP_WAIT_SECONDS", "120")),
        )


@dataclass
class RunResult:
    run_id: str
    source_file: str
    total: int
    inserted: int
    duplicates: int
    errors: int
    status: str
    duration_ms: float


def build_telemetry(settings: WorkerSettings) -> Telemetry:
    return Telemetry(
        service_name=settings.service_name,
        endpoint=settings.otel_endpoint,
        disabled=settings.otel_disabled,
    )


def wait_for_otlp(endpoint: str, timeout_seconds: int) -> bool:
    """Wait until the OTLP endpoint accepts TCP connections."""
    parsed = urlparse(endpoint)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    deadline = time.monotonic() + max(timeout_seconds, 0)
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=2):
                return True
        except OSError:
            time.sleep(1)
    return False


def process_file(
    path: Path,
    *,
    store: CfStore,
    telemetry: Telemetry,
    settings: WorkerSettings,
) -> RunResult:
    started = time.perf_counter()
    run_id = store.start_run(str(path))

    with telemetry.start_span("cf_logpush.ingest", {"cf.source_file": path.name}) as span:
        try:
            result = parse_file(
                path,
                ip_hash=make_ip_hasher(settings.ip_hash_secret),
                strict=settings.strict,
            )
            inserted, duplicates = store.insert_records(result.records, str(path))
            errors = len(result.errors)
            status = "ok" if errors == 0 else ("partial" if result.records else "error")
            duration_ms = (time.perf_counter() - started) * 1000
            store.finish_run(
                run_id,
                total=result.total,
                inserted=inserted,
                duplicates=duplicates,
                errors=errors,
                status=status,
                error_text="\n".join(result.errors[:20]) or None,
            )
            for record in result.records:
                telemetry.record_request(record)
            telemetry.record_batch(
                source_file=path.name,
                total=result.total,
                inserted=inserted,
                duplicates=duplicates,
                errors=errors,
                duration_ms=duration_ms,
            )
            telemetry.log(
                "INFO" if status == "ok" else "WARN",
                "Cloudflare Logpush batch processed",
                {
                    "cf.source_file": path.name,
                    "cf.total": result.total,
                    "cf.inserted": inserted,
                    "cf.duplicates": duplicates,
                    "cf.errors": errors,
                    "cf.status": status,
                },
            )
            if span is not None:
                span.set_attribute("cf.total", result.total)
                span.set_attribute("cf.inserted", inserted)
                span.set_attribute("cf.duplicates", duplicates)
                span.set_attribute("cf.errors", errors)
                span.set_attribute("cf.status", status)
            return RunResult(
                run_id=run_id,
                source_file=str(path),
                total=result.total,
                inserted=inserted,
                duplicates=duplicates,
                errors=errors,
                status=status,
                duration_ms=round(duration_ms, 2),
            )
        except Exception as exc:
            duration_ms = (time.perf_counter() - started) * 1000
            store.finish_run(
                run_id,
                total=0,
                inserted=0,
                duplicates=0,
                errors=1,
                status="error",
                error_text=str(exc),
            )
            telemetry.log(
                "ERROR",
                "Cloudflare Logpush batch failed",
                {"cf.source_file": path.name, "cf.error": str(exc)},
            )
            if span is not None:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise


def discover_files(inbox: Path) -> list[Path]:
    if not inbox.exists():
        return []
    paths = []
    for path in inbox.rglob("*"):
        if not path.is_file() or path.name.startswith("."):
            continue
        lower = path.name.lower()
        if any(lower.endswith(suffix) for suffix in SUPPORTED_SUFFIXES):
            paths.append(path)
    return sorted(paths)


def watch_inbox(
    inbox: Path,
    *,
    store: CfStore,
    telemetry: Telemetry,
    settings: WorkerSettings,
) -> None:
    seen: dict[tuple[str, int, int], None] = {}
    LOG.info("Watching %s every %ss", inbox, settings.watch_interval)
    while True:
        for path in discover_files(inbox):
            stat = path.stat()
            key = (str(path), stat.st_mtime_ns, stat.st_size)
            if key in seen:
                continue
            try:
                result = process_file(path, store=store, telemetry=telemetry, settings=settings)
            except Exception as exc:
                # Do not mark the file as seen: the next interval retries it.
                LOG.exception("Failed to process %s; will retry: %s", path, exc)
                continue
            seen[key] = None
            print(json.dumps(asdict(result), ensure_ascii=False), flush=True)
        time.sleep(max(settings.watch_interval, 1))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ingest Cloudflare Logpush HTTP request logs")
    parser.add_argument("--once", nargs="+", metavar="PATH", help="Process one or more files, then exit")
    parser.add_argument("--watch", metavar="DIR", help="Watch a directory for new files")
    parser.add_argument("--interval", type=int, default=None, help="Watch interval in seconds")
    parser.add_argument("--strict", action="store_true", help="Reject unknown fields and malformed records")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if bool(args.once) == bool(args.watch):
        print("Choose exactly one of --once PATH... or --watch DIR", file=sys.stderr)
        return 2

    settings = WorkerSettings.from_env()
    if args.strict:
        settings = WorkerSettings(**{**asdict(settings), "strict": True})
    if args.interval is not None:
        settings = WorkerSettings(**{**asdict(settings), "watch_interval": args.interval})

    store = CfStore(settings.db_path)
    store.init()
    telemetry = build_telemetry(settings)

    try:
        if not settings.otel_disabled and not wait_for_otlp(
            settings.otel_endpoint, settings.otlp_wait_seconds
        ):
            LOG.warning(
                "OTLP endpoint %s was not reachable after %ss; continuing and letting exporters retry",
                settings.otel_endpoint,
                settings.otlp_wait_seconds,
            )
        if args.once:
            failed = False
            for raw_path in args.once:
                path = Path(raw_path)
                try:
                    result = process_file(path, store=store, telemetry=telemetry, settings=settings)
                    print(json.dumps(asdict(result), ensure_ascii=False), flush=True)
                    failed = failed or result.errors > 0
                except Exception as exc:
                    LOG.error("Failed to process %s: %s", path, exc)
                    failed = True
            return 1 if failed else 0

        watch_inbox(Path(args.watch), store=store, telemetry=telemetry, settings=settings)
        return 0
    except KeyboardInterrupt:
        return 130
    finally:
        telemetry.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
