"""Cloudflare Logpush HTTP request schema.

This module is the canonical field map shared by the local worker, the Logpush
job configs, and the BigQuery DDL. Keeping it in one place makes drift visible
in tests.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    column: str
    kind: str  # string | int | timestamp | array_string
    required: bool = False
    waf: bool = False
    description: str = ""


CF_FIELDS: tuple[Field, ...] = (
    Field("RayID", "ray_id", "string", required=True, description="Unique Cloudflare request identifier"),
    Field("EdgeStartTimestamp", "edge_start_timestamp", "timestamp", required=True, description="Edge request start"),
    Field("EdgeEndTimestamp", "edge_end_timestamp", "timestamp", description="Edge response end"),
    Field("EdgeTimeToFirstByteMs", "edge_time_to_first_byte_ms", "int", description="Time to first byte in ms"),
    Field("EdgeColoCode", "edge_colo_code", "string", description="Cloudflare colo IATA code"),
    Field("ClientIP", "client_ip", "string", description="Client IP; hashed locally, raw only in BigQuery"),
    Field("ClientCountry", "client_country", "string", description="2-letter client country"),
    Field("ClientASN", "client_asn", "int", description="Client ASN"),
    Field("ClientDeviceType", "client_device_type", "string", description="Device category"),
    Field("ClientRequestHost", "client_request_host", "string", description="Requested hostname"),
    Field("ClientRequestMethod", "client_request_method", "string", description="HTTP method"),
    Field("ClientRequestURI", "client_request_uri", "string", description="Path and query string"),
    Field("ClientRequestProtocol", "client_request_protocol", "string", description="HTTP protocol"),
    Field("ClientRequestReferer", "client_request_referer", "string", description="Referer header"),
    Field("ClientRequestUserAgent", "client_request_user_agent", "string", description="User-Agent header"),
    Field("EdgeResponseStatus", "edge_response_status", "int", description="Status returned to client"),
    Field("EdgeResponseBytes", "edge_response_bytes", "int", description="Bytes sent to client"),
    Field("EdgeResponseContentType", "edge_response_content_type", "string", description="Response MIME type"),
    Field("OriginResponseStatus", "origin_response_status", "int", description="Origin status"),
    Field("OriginResponseDurationMs", "origin_response_duration_ms", "int", description="Origin duration in ms"),
    Field("CacheCacheStatus", "cache_cache_status", "string", description="Cache status"),
    Field("CacheResponseBytes", "cache_response_bytes", "int", description="Bytes served from cache"),
    Field("WAFAttackScore", "waf_attack_score", "int", waf=True, description="WAF attack score"),
    Field("WAFSQLiAttackScore", "waf_sqli_attack_score", "int", waf=True, description="WAF SQLi score"),
    Field("WAFXSSAttackScore", "waf_xss_attack_score", "int", waf=True, description="WAF XSS score"),
    Field("WAFRCEAttackScore", "waf_rce_attack_score", "int", waf=True, description="WAF RCE score"),
    Field("FirewallMatchesActions", "firewall_matches_actions", "array_string", description="WAF actions"),
    Field("FirewallMatchesRuleIDs", "firewall_matches_rule_ids", "array_string", description="WAF rule IDs"),
    Field("SecurityLevel", "security_level", "string", description="Zone security level"),
)

FIELD_BY_NAME: dict[str, Field] = {field.name: field for field in CF_FIELDS}
ALL_FIELD_NAMES: tuple[str, ...] = tuple(field.name for field in CF_FIELDS)
WAF_FIELD_NAMES: tuple[str, ...] = tuple(field.name for field in CF_FIELDS if field.waf)
DEFAULT_FIELD_NAMES: tuple[str, ...] = tuple(field.name for field in CF_FIELDS if not field.waf)
SQLITE_COLUMN_BY_FIELD: dict[str, str] = {field.name: field.column for field in CF_FIELDS}


def sqlite_ddl() -> str:
    lines = [
        "CREATE TABLE IF NOT EXISTS cf_http_requests (",
        "    ray_id TEXT PRIMARY KEY,",
    ]
    for field in CF_FIELDS:
        # ClientIP is deliberately not stored locally. Only its HMAC hash is.
        if field.name in {"RayID", "ClientIP"}:
            continue
        sql_type = "INTEGER" if field.kind == "int" else "TEXT"
        nullability = " NOT NULL" if field.required else ""
        lines.append(f"    {field.column} {sql_type}{nullability},")
    lines.extend(
        [
            "    client_ip_hash TEXT,",
            "    ingested_at TEXT NOT NULL,",
            "    source_file TEXT",
            ");",
            "CREATE INDEX IF NOT EXISTS idx_cf_http_requests_start ON cf_http_requests(edge_start_timestamp);",
            "CREATE INDEX IF NOT EXISTS idx_cf_http_requests_host ON cf_http_requests(client_request_host);",
            "CREATE INDEX IF NOT EXISTS idx_cf_http_requests_status ON cf_http_requests(edge_response_status);",
            "CREATE INDEX IF NOT EXISTS idx_cf_http_requests_cache ON cf_http_requests(cache_cache_status);",
            "CREATE TABLE IF NOT EXISTS cf_ingest_runs (",
            "    run_id TEXT PRIMARY KEY,",
            "    source_file TEXT NOT NULL,",
            "    started_at TEXT NOT NULL,",
            "    finished_at TEXT,",
            "    total_records INTEGER NOT NULL DEFAULT 0,",
            "    inserted INTEGER NOT NULL DEFAULT 0,",
            "    duplicates INTEGER NOT NULL DEFAULT 0,",
            "    errors INTEGER NOT NULL DEFAULT 0,",
            "    status TEXT NOT NULL,",
            "    error_text TEXT",
            ");",
        ]
    )
    return "\n".join(lines)
