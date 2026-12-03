from __future__ import annotations

import gzip
import json
import sqlite3
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from opentelemetry.sdk._logs.export import InMemoryLogExporter
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from pipelines.cf_logpush import worker as worker_module
from pipelines.cf_logpush.otel import Telemetry
from pipelines.cf_logpush.parser import make_ip_hasher, parse_file, parse_text
from pipelines.cf_logpush.schema import ALL_FIELD_NAMES, DEFAULT_FIELD_NAMES, sqlite_ddl
from pipelines.cf_logpush.store import CfStore
from pipelines.cf_logpush.worker import (
    RunResult,
    WorkerSettings,
    discover_files,
    main,
    process_file,
    wait_for_otlp,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "cloudflare" / "http_requests.ndjson"
SECRET = "test-cf-ip-secret"


def test_logpush_field_configs_match_schema() -> None:
    default = json.loads((ROOT / "cloudflare" / "logpush.http_requests.json").read_text())
    with_waf = json.loads((ROOT / "cloudflare" / "logpush.http_requests.waf.json").read_text())
    assert tuple(default["output_options"]["field_names"]) == DEFAULT_FIELD_NAMES
    assert tuple(with_waf["output_options"]["field_names"]) == ALL_FIELD_NAMES
    assert default["output_options"]["timestamp_format"] == "rfc3339"
    assert default["output_options"]["CVE-2021-44228"] is True


def test_bigquery_ddl_contains_every_cloudflare_field() -> None:
    ddl = (ROOT / "sql" / "bigquery" / "cf_datalake.sql").read_text()
    for name in ALL_FIELD_NAMES:
        assert f"  {name} " in ddl, f"{name} missing from BigQuery DDL"


def test_sqlite_ddl_excludes_raw_client_ip() -> None:
    ddl = sqlite_ddl()
    assert "client_ip_hash TEXT" in ddl
    assert "client_ip TEXT" not in ddl
    assert "raw_event" not in ddl
    assert "client_request_uri TEXT" in ddl


def test_parse_fixture_ndjson() -> None:
    result = parse_file(FIXTURE, ip_hash=make_ip_hasher(SECRET))
    assert result.total == 40
    assert len(result.records) == 40
    assert result.errors == []
    first = result.records[0]
    assert first["ray_id"] == "0000000000000001"
    assert first["edge_start_timestamp"] == "2026-12-02T08:00:43Z"
    assert first["firewall_matches_actions"] == '["allow"]'
    assert len(first["client_ip_hash"]) == 64
    assert "192.0.2.1" not in json.dumps(first)


def test_parse_gzip_and_json_array(tmp_path: Path) -> None:
    records = [
        {
            "RayID": "abc",
            "EdgeStartTimestamp": "2026-12-02T08:00:00Z",
            "ClientRequestHost": "coyoacan.urdaibayc.com",
        }
    ]
    text = json.dumps(records)
    result = parse_text(text, ip_hash=make_ip_hasher(SECRET))
    assert result.total == 1
    assert result.records[0]["ray_id"] == "abc"

    compressed_path = tmp_path / "batch.json.gz"
    compressed_path.write_bytes(gzip.compress(text.encode()))
    compressed_result = parse_file(compressed_path, ip_hash=make_ip_hasher(SECRET))
    assert compressed_result.total == 1
    assert compressed_result.records[0]["ray_id"] == "abc"


def test_parse_unixnano_timestamp() -> None:
    unix_nano = int(datetime(2026, 12, 2, 8, tzinfo=timezone.utc).timestamp() * 1_000_000_000)
    result = parse_text(
        json.dumps([{"RayID": "ts1", "EdgeStartTimestamp": unix_nano}]),
        ip_hash=make_ip_hasher(SECRET),
    )
    assert result.errors == []
    assert result.records[0]["edge_start_timestamp"] == "2026-12-02T08:00:00Z"


def test_parse_requires_ray_id_and_strict_unknown_fields() -> None:
    missing = parse_text(json.dumps([{"EdgeStartTimestamp": "2026-12-02T08:00:00Z"}]))
    assert missing.records == []
    assert any("RayID" in error for error in missing.errors)

    unknown = parse_text(
        json.dumps([{"RayID": "x", "EdgeStartTimestamp": "2026-12-02T08:00:00Z", "Nope": 1}]),
        strict=True,
    )
    assert unknown.records == []
    assert any("unknown fields" in error for error in unknown.errors)


def test_store_dedupe_and_no_raw_ip(tmp_path: Path) -> None:
    store = CfStore(tmp_path / "cf.sqlite3")
    store.init()
    result = parse_file(FIXTURE, ip_hash=make_ip_hasher(SECRET))
    inserted, duplicates = store.insert_records(result.records, str(FIXTURE))
    assert inserted == 40
    assert duplicates == 0

    inserted, duplicates = store.insert_records(result.records, str(FIXTURE))
    assert inserted == 0
    assert duplicates == 40
    assert store.count_requests() == 40

    with store.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(cf_http_requests)")}
        assert "client_ip" not in columns
        assert "raw_event" not in columns
        row = conn.execute(
            "SELECT client_ip_hash, firewall_matches_actions FROM cf_http_requests LIMIT 1"
        ).fetchone()
    assert len(row["client_ip_hash"]) == 64
    assert row["firewall_matches_actions"] == '["allow"]'

    db_bytes = (tmp_path / "cf.sqlite3").read_bytes()
    assert b"192.0.2.1" not in db_bytes


def test_worker_once_and_run_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "worker.sqlite3"
    monkeypatch.setenv("CF_DB", str(db_path))
    monkeypatch.setenv("CF_IP_HASH_SECRET", SECRET)
    monkeypatch.setenv("OTEL_SDK_DISABLED", "1")
    assert main(["--once", str(FIXTURE)]) == 0

    store = CfStore(db_path)
    assert store.count_requests() == 40
    run = store.latest_run()
    assert run is not None
    assert run["status"] == "ok"
    assert run["inserted"] == 40
    assert run["duplicates"] == 0
    assert run["errors"] == 0


def test_telemetry_in_memory_exporters(tmp_path: Path) -> None:
    metric_reader = InMemoryMetricReader()
    span_exporter = InMemorySpanExporter()
    log_exporter = InMemoryLogExporter()
    telemetry = Telemetry(
        service_name="cf-logpush-worker-test",
        endpoint="http://unused:4318",
        metric_reader=metric_reader,
        span_exporter=span_exporter,
        log_exporter=log_exporter,
    )
    telemetry.record_request(
        {
            "client_request_host": "coyoacan.urdaibayc.com",
            "edge_response_status": 200,
            "cache_cache_status": "hit",
            "client_country": "MX",
            "client_request_method": "GET",
            "edge_response_bytes": 123,
            "edge_time_to_first_byte_ms": 12,
            "origin_response_duration_ms": 34,
            "waf_attack_score": 99,
        }
    )
    telemetry.record_batch(
        source_file="test.ndjson",
        total=1,
        inserted=1,
        duplicates=0,
        errors=0,
        duration_ms=3.5,
    )
    with telemetry.start_span("test-batch", {"cf.file": "test.ndjson"}):
        pass
    telemetry.log("INFO", "test log", {"cf.source_file": "test.ndjson"})
    telemetry.shutdown()

    data = metric_reader.get_metrics_data()
    names = {
        metric.name
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }
    assert "cf.requests" in names
    assert "cf.ingest.inserted" in names
    assert "cf.edge.ttfb.ms" in names

    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "test-batch"

    logs = log_exporter.get_finished_logs()
    assert len(logs) == 1
    assert logs[0].log_record.body == "test log"


def test_watch_discovery(tmp_path: Path) -> None:
    (tmp_path / "a.ndjson").write_text("{}\n")
    (tmp_path / "b.txt").write_text("ignore")
    (tmp_path / ".hidden.ndjson").write_text("{}\n")
    names = [path.name for path in discover_files(tmp_path)]
    assert names == ["a.ndjson"]


def test_worker_settings_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CF_DB", str(tmp_path / "x.sqlite3"))
    settings = WorkerSettings.from_env()
    assert settings.db_path == (tmp_path / "x.sqlite3").resolve()
    assert settings.service_name == "cf-logpush-worker"


def make_settings(tmp_path: Path, *, disabled: bool = False) -> WorkerSettings:
    return WorkerSettings(
        db_path=tmp_path / "cf.sqlite3",
        ip_hash_secret=SECRET,
        strict=False,
        otel_endpoint="http://127.0.0.1:9",
        otel_disabled=disabled,
        service_name="cf-logpush-worker-test",
        watch_interval=10,
        otlp_wait_seconds=1,
    )


def test_process_file_emits_span_and_logs(tmp_path: Path) -> None:
    metric_reader = InMemoryMetricReader()
    span_exporter = InMemorySpanExporter()
    log_exporter = InMemoryLogExporter()
    telemetry = Telemetry(
        service_name="cf-logpush-worker-test",
        endpoint="http://unused:4318",
        metric_reader=metric_reader,
        span_exporter=span_exporter,
        log_exporter=log_exporter,
    )
    store = CfStore(tmp_path / "cf.sqlite3")
    store.init()

    result = process_file(
        FIXTURE,
        store=store,
        telemetry=telemetry,
        settings=make_settings(tmp_path),
    )
    telemetry.shutdown()

    assert result.inserted == 40
    spans = span_exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].name == "cf_logpush.ingest"
    assert spans[0].attributes["cf.total"] == 40
    assert spans[0].attributes["cf.inserted"] == 40

    logs = log_exporter.get_finished_logs()
    assert len(logs) == 1
    assert logs[0].log_record.body == "Cloudflare Logpush batch processed"


def test_non_duplicate_constraint_is_not_ignored(tmp_path: Path) -> None:
    store = CfStore(tmp_path / "cf.sqlite3")
    store.init()
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_records([{"ray_id": "missing-required-fields"}], "bad.ndjson")


def test_watch_retries_a_failed_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "batch.ndjson").write_text("{}\n", encoding="utf-8")
    settings = make_settings(tmp_path, disabled=True)
    calls = {"process": 0, "sleep": 0}
    result = RunResult(
        run_id="run_test",
        source_file=str(tmp_path / "batch.ndjson"),
        total=1,
        inserted=1,
        duplicates=0,
        errors=0,
        status="ok",
        duration_ms=1.0,
    )

    def fake_process(*args, **kwargs):
        calls["process"] += 1
        if calls["process"] == 1:
            raise RuntimeError("collector not ready")
        return result

    def fake_sleep(seconds):
        calls["sleep"] += 1
        if calls["sleep"] >= 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(worker_module, "process_file", fake_process)
    monkeypatch.setattr(worker_module.time, "sleep", fake_sleep)

    with pytest.raises(KeyboardInterrupt):
        worker_module.watch_inbox(tmp_path, store=None, telemetry=None, settings=settings)

    assert calls["process"] == 2


def test_wait_for_otlp_timeout(tmp_path: Path) -> None:
    assert wait_for_otlp("http://127.0.0.1:9", 1) is False


class _OTLPHandler(BaseHTTPRequestHandler):
    requests: list[tuple[str, bytes]] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length", "0"))
        body = self.rfile.read(length)
        self.server.requests.append((self.path, body))  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):  # noqa: D401
        return


def test_real_otlp_log_exporter_encodes_resource() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OTLPHandler)
    server.requests = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        telemetry = Telemetry(
            service_name="cf-logpush-worker-test",
            endpoint=f"http://127.0.0.1:{port}",
        )
        telemetry.log("INFO", "hello-otlp", {"cf.test": "true"})
        telemetry.shutdown()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    paths = [path for path, _ in server.requests]  # type: ignore[attr-defined]
    bodies = b"".join(body for _, body in server.requests)  # type: ignore[attr-defined]
    assert any(path.endswith("/v1/logs") for path in paths)
    assert b"hello-otlp" in bodies


def test_dashboard_and_compose_files_are_valid() -> None:
    dashboard = json.loads(
        (ROOT / "observability" / "grafana" / "dashboards" / "cloudflare-http-requests.json").read_text()
    )
    assert dashboard["uid"] == "cf-http-local"
    assert len(dashboard["panels"]) >= 10

    with (ROOT / "compose.yaml").open(encoding="utf-8") as handle:
        main_compose = yaml.safe_load(handle)
    with (ROOT / "compose.pipelines.yaml").open(encoding="utf-8") as handle:
        pipeline_compose = yaml.safe_load(handle)

    assert set(main_compose["services"]) == {"app", "caddy"}
    assert set(pipeline_compose["services"]) == {"lgtm", "cf-worker"}
    assert "pipeline_data" in pipeline_compose["volumes"]
