"""OpenTelemetry setup for the Cloudflare ingestion worker."""

from __future__ import annotations

import time
from contextlib import nullcontext
from typing import Any

from opentelemetry._logs import SeverityNumber
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider, LogRecord
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import INVALID_SPAN_ID, INVALID_TRACE_ID, TraceFlags


class Telemetry:
    def __init__(
        self,
        *,
        service_name: str,
        endpoint: str,
        disabled: bool = False,
        metric_reader: MetricReader | None = None,
        span_exporter: SpanExporter | None = None,
        log_exporter: Any | None = None,
    ):
        self.disabled = disabled
        self.tracer = None
        self.meter = None
        self.logger = None
        self.resource = None
        self.tracer_provider = None
        self.meter_provider = None
        self.logger_provider = None

        if disabled:
            return

        resource = Resource.create(
            {
                "service.name": service_name,
                "service.namespace": "home_sweet_home",
                "deployment.environment": "local",
            }
        )
        self.resource = resource
        base = endpoint.rstrip("/")

        trace_provider = TracerProvider(resource=resource)
        trace_provider.add_span_processor(
            BatchSpanProcessor(span_exporter or OTLPSpanExporter(endpoint=f"{base}/v1/traces"))
        )
        self.tracer_provider = trace_provider
        self.tracer = trace_provider.get_tracer("cf_logpush")

        reader = metric_reader or PeriodicExportingMetricReader(
            OTLPMetricExporter(endpoint=f"{base}/v1/metrics"),
            export_interval_millis=5000,
        )
        meter_provider = MeterProvider(resource=resource, metric_readers=[reader])
        self.meter_provider = meter_provider
        self.meter = meter_provider.get_meter("cf_logpush")

        log_provider = LoggerProvider(resource=resource)
        log_provider.add_log_record_processor(
            BatchLogRecordProcessor(log_exporter or OTLPLogExporter(endpoint=f"{base}/v1/logs"))
        )
        self.logger_provider = log_provider
        self.logger = log_provider.get_logger("cf_logpush")

        self.requests = self.meter.create_counter(
            "cf.requests", unit="1", description="Cloudflare HTTP requests ingested"
        )
        self.response_bytes = self.meter.create_counter(
            "cf.response.bytes", unit="1", description="Response bytes"
        )
        self.cache_hits = self.meter.create_counter(
            "cf.cache.hits", unit="1", description="Cache hits"
        )
        self.ingest_records = self.meter.create_counter(
            "cf.ingest.records", unit="1", description="Records accepted by the parser"
        )
        self.ingest_inserted = self.meter.create_counter(
            "cf.ingest.inserted", unit="1", description="Rows inserted into SQLite"
        )
        self.ingest_duplicates = self.meter.create_counter(
            "cf.ingest.duplicates", unit="1", description="Duplicate RayID rows"
        )
        self.ingest_errors = self.meter.create_counter(
            "cf.ingest.errors", unit="1", description="Parse/ingest errors"
        )
        self.ingest_duration = self.meter.create_histogram(
            "cf.ingest.duration.ms", unit="", description="Ingest duration in milliseconds"
        )
        self.edge_ttfb = self.meter.create_histogram(
            "cf.edge.ttfb.ms", unit="", description="Edge time to first byte in milliseconds"
        )
        self.origin_duration = self.meter.create_histogram(
            "cf.origin.duration.ms", unit="", description="Origin response duration in milliseconds"
        )
        self.waf_score = self.meter.create_histogram(
            "cf.waf.score", unit="1", description="WAF attack score"
        )

    def start_span(self, name: str, attributes: dict[str, Any] | None = None):
        if self.disabled or self.tracer is None:
            return nullcontext(None)
        return self.tracer.start_as_current_span(name, attributes=attributes)

    def record_request(self, record: dict[str, Any]) -> None:
        if self.disabled:
            return
        assert self.requests is not None
        attributes = {
            "host": record.get("client_request_host") or "unknown",
            "status": str(record.get("edge_response_status") or "unknown"),
            "cache_status": record.get("cache_cache_status") or "unknown",
            "country": record.get("client_country") or "unknown",
            "method": record.get("client_request_method") or "unknown",
        }
        self.requests.add(1, attributes)
        if record.get("edge_response_bytes") is not None:
            self.response_bytes.add(int(record["edge_response_bytes"]), attributes)
        if record.get("cache_cache_status") == "hit":
            self.cache_hits.add(1, {"host": attributes["host"]})
        if record.get("edge_time_to_first_byte_ms") is not None:
            self.edge_ttfb.record(int(record["edge_time_to_first_byte_ms"]), {"host": attributes["host"]})
        if record.get("origin_response_duration_ms") is not None:
            self.origin_duration.record(
                int(record["origin_response_duration_ms"]), {"host": attributes["host"]}
            )
        if record.get("waf_attack_score") is not None:
            self.waf_score.record(int(record["waf_attack_score"]), {"host": attributes["host"]})

    def record_batch(
        self,
        *,
        source_file: str,
        total: int,
        inserted: int,
        duplicates: int,
        errors: int,
        duration_ms: float,
    ) -> None:
        if self.disabled:
            return
        assert self.ingest_records is not None
        attributes = {"source_file": source_file}
        self.ingest_records.add(total, attributes)
        self.ingest_inserted.add(inserted, attributes)
        self.ingest_duplicates.add(duplicates, attributes)
        self.ingest_errors.add(errors, attributes)
        self.ingest_duration.record(duration_ms, attributes)

    def log(self, severity: str, message: str, attributes: dict[str, Any] | None = None) -> None:
        if self.disabled or self.logger is None:
            return
        severity_number = {
            "DEBUG": SeverityNumber.DEBUG,
            "INFO": SeverityNumber.INFO,
            "WARN": SeverityNumber.WARN,
            "ERROR": SeverityNumber.ERROR,
        }.get(severity.upper(), SeverityNumber.INFO)
        now = time.time_ns()
        self.logger.emit(
            LogRecord(
                timestamp=now,
                observed_timestamp=now,
                trace_id=INVALID_TRACE_ID,
                span_id=INVALID_SPAN_ID,
                trace_flags=TraceFlags(0),
                severity_text=severity.upper(),
                severity_number=severity_number,
                body=message,
                resource=self.resource,
                attributes=attributes or {},
            )
        )

    def shutdown(self) -> None:
        if self.disabled:
            return
        for provider in (self.tracer_provider, self.meter_provider, self.logger_provider):
            if provider is not None:
                try:
                    provider.shutdown()
                except Exception:
                    pass
