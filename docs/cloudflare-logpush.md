# Cloudflare Logpush local pipeline

This branch adds a local ingestion pipeline around the Cloudflare `http_requests`
Logpush dataset and an all-in-one observability backend.

## What runs

```text
fixtures/cloudflare/http_requests.ndjson
        │
        ▼
cf-worker (Python)
  ├── validates the Cloudflare field map
  ├── normalizes timestamps and arrays
  ├── writes data/cf.sqlite3
  └── emits OTLP metrics, logs, traces
        │
        ▼
grafana/otel-lgtm:0.29.0
  ├── OpenTelemetry Collector
  ├── Prometheus
  ├── Loki
  ├── Tempo
  ├── Pyroscope
  └── Grafana
```

The official `grafana/otel-lgtm` image uses **Prometheus**, not Mimir, for local
metrics. Mimir remains a production option; nothing in this local branch depends
on it.

## Start the local pipeline

```sh
make pipelines-up
make pipelines-wait
```

`compose.pipelines.yaml` is a separate Compose project
(`home_sweet_home_pipelines`), so it only starts `lgtm` and `cf-worker` and does
not conflict with the app running on port 8080. `make pipelines-wait` polls
Grafana, Prometheus, and the OTLP port until the stack is actually ready.

Grafana’s first startup can spend **10–30 minutes** migrating its SQLite
database on slow disks. The `/data` volume is persisted, so this cost is paid
once. `make pipelines-wait` defaults to a 30-minute timeout; override it with
`LGTM_WAIT_SECONDS=...` if needed.

Open:

- Grafana: <http://127.0.0.1:3000> — default `admin` / `admin`
- Prometheus: <http://127.0.0.1:9090>
- OTLP HTTP: `http://127.0.0.1:4318`
- OTLP gRPC: `http://127.0.0.1:4317`

The worker starts in watch mode and ingests every supported file under
`fixtures/cloudflare/`. The dashboard is provisioned automatically under
**Dashboards → Pipelines → Cloudflare HTTP Requests · local pipeline**.

Useful commands:

```sh
make pipelines-logs
make pipelines-wait
make pipeline-once
make pipelines-down
```

`make pipeline-once` runs the worker once against the synthetic fixture and
prints a JSON summary. `make pipeline-test` runs only the pipeline tests.

## Local worker CLI

```sh
# one-shot
.venv/bin/python -m pipelines.cf_logpush.worker --once fixtures/cloudflare/http_requests.ndjson

# watch
.venv/bin/python -m pipelines.cf_logpush.worker --watch fixtures/cloudflare
```

Environment:

```text
CF_DB=/data/cf.sqlite3
CF_IP_HASH_SECRET=change-me
CF_STRICT=0
CF_WATCH_INTERVAL=10
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
OTEL_SERVICE_NAME=cf-logpush-worker
OTEL_SDK_DISABLED=0
```

Set `OTEL_SDK_DISABLED=1` for offline tests. `CF_STRICT=1` rejects unknown
fields and malformed records instead of skipping them.

## Local SQLite schema

The normalized table is `cf_http_requests`. Arrays are stored as JSON text:

```text
FirewallMatchesActions  → firewall_matches_actions TEXT
FirewallMatchesRuleIDs  → firewall_matches_rule_ids TEXT
```

`RayID` is the primary key, so retried Logpush batches are deduplicated on
insert. The local table intentionally has **no raw `ClientIP` column** and no
raw event blob. It stores only `client_ip_hash` (HMAC-SHA256 with
`CF_IP_HASH_SECRET`).

`cf_ingest_runs` records one row per processed file with counts and status.

## BigQuery schema

`sql/bigquery/cf_datalake.sql` contains the partitioned and clustered DDL for
`cf_datalake.http_requests`.

Key points:

- `PARTITION BY DATE(EdgeStartTimestamp)`
- `CLUSTER BY ClientRequestHost, EdgeResponseStatus, CacheCacheStatus`
- 90-day partition expiration
- `require_partition_filter = TRUE` as a cost guard
- `http_requests_deduped` view for retry-safe analysis
- `http_requests_safe` view that excludes raw IP, referer, user-agent, and the
  query string

Cloudflare supports BigQuery as a native Logpush destination. The
`destination_conf` format is:

```text
bq://projects/<PROJECT_ID>/datasets/<DATASET_ID>/tables/<TABLE_ID>?credentials=<ENCODED_VALUE>
```

The service account needs at least `bigquery.tables.updateData`.

## Logpush configuration

Two ready-to-use payloads are included:

- `cloudflare/logpush.http_requests.json` — default, no WAF score fields
- `cloudflare/logpush.http_requests.waf.json` — includes the four WAF score
  fields

Use the WAF variant only when the zone has WAF Attack Score enabled. The BigQuery
table keeps nullable WAF columns either way.

`timestamp_format` is `rfc3339`. Cloudflare’s API default is `unixnano`; the
dashboard defaults to RFC3339. `rfc3339` is required for clean BigQuery
`TIMESTAMP` ingestion.

`CVE-2021-44228` redaction is enabled in both configs.

The local worker accepts records with or without WAF fields, so both variants
work against the same parser.

## Privacy and retention

- Local SQLite stores only a hashed client IP.
- The BigQuery raw table contains `ClientIP`, `ClientRequestReferer`,
  `ClientRequestUserAgent`, and the full `ClientRequestURI`. Treat these as
  sensitive and restrict access.
- Share `cf_datalake.http_requests_safe` with clients and dashboards.
- Partition expiration is 90 days. Adjust it to the client agreement.
- Do not add real migrant or patient data to fixtures.

## Real Logpush receiver

This branch deliberately stops at local fixture ingestion. A real receiver needs
a public HTTPS endpoint, Cloudflare authentication, Cloudflare IP allowlisting,
and replay protection. That belongs in the next branch.

## Schema parity tests

`tests/test_cf_logpush.py` checks that:

- the default Logpush `field_names` match the canonical non-WAF schema
- the WAF Logpush `field_names` match the canonical full schema
- every canonical field appears in the BigQuery DDL
- raw `ClientIP` and raw event JSON never reach SQLite
- NDJSON, JSON arrays, gzip, RFC3339, UnixNano, dedupe, and OTel exporters work
