-- Local SQLite mirror for Cloudflare HTTP request logs.
-- Raw ClientIP is intentionally absent; only client_ip_hash is stored locally.

CREATE TABLE IF NOT EXISTS cf_http_requests (
    ray_id TEXT PRIMARY KEY,
    edge_start_timestamp TEXT NOT NULL,
    edge_end_timestamp TEXT,
    edge_time_to_first_byte_ms INTEGER,
    edge_colo_code TEXT,
    client_country TEXT,
    client_asn INTEGER,
    client_device_type TEXT,
    client_request_host TEXT,
    client_request_method TEXT,
    client_request_uri TEXT,
    client_request_protocol TEXT,
    client_request_referer TEXT,
    client_request_user_agent TEXT,
    edge_response_status INTEGER,
    edge_response_bytes INTEGER,
    edge_response_content_type TEXT,
    origin_response_status INTEGER,
    origin_response_duration_ms INTEGER,
    cache_cache_status TEXT,
    cache_response_bytes INTEGER,
    waf_attack_score INTEGER,
    waf_sqli_attack_score INTEGER,
    waf_xss_attack_score INTEGER,
    waf_rce_attack_score INTEGER,
    firewall_matches_actions TEXT,
    firewall_matches_rule_ids TEXT,
    security_level TEXT,
    client_ip_hash TEXT,
    ingested_at TEXT NOT NULL,
    source_file TEXT
);

CREATE INDEX IF NOT EXISTS idx_cf_http_requests_start ON cf_http_requests(edge_start_timestamp);
CREATE INDEX IF NOT EXISTS idx_cf_http_requests_host ON cf_http_requests(client_request_host);
CREATE INDEX IF NOT EXISTS idx_cf_http_requests_status ON cf_http_requests(edge_response_status);
CREATE INDEX IF NOT EXISTS idx_cf_http_requests_cache ON cf_http_requests(cache_cache_status);

CREATE TABLE IF NOT EXISTS cf_ingest_runs (
    run_id TEXT PRIMARY KEY,
    source_file TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    total_records INTEGER NOT NULL DEFAULT 0,
    inserted INTEGER NOT NULL DEFAULT 0,
    duplicates INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    error_text TEXT
);
