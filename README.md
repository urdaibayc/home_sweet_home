# home_sweet_home

A local-first, multi-tenant MVP for two demo clients:

- **Consultorios Coyoacán** — lead-generation landing page, terminal onboarding, and a demo portal.
- **Corredores de Migración** — informational landing page, terminal onboarding, and a demo data gallery.

This is a **sanity-check MVP**. It uses JSON fixtures, SQLite, and local disk. No GCP, Firebase, WhatsApp, Meta, TikTok, or Neo4j credentials are required. External integrations are represented by adapter boundaries and placeholders.

> All data in this repository is synthetic. The upstream repository is public; do not commit real client, migrant, patient, or lead data.

## What works

- Host-based tenant routing (`coyoacan.localhost`, `migracion.localhost`)
- Tenant-specific landing pages (Spanish-first), lead form, UTM capture, WhatsApp CTA
- Terminal experience with random cursor blink, fake auth options, error modal, code-of-conduct trap, and rooms
- Visitor cookie + server-side session in SQLite
- Familiarity score from cookie, IP HMAC, header hash, and geo headers
- Telemetry batches written to local JSONL and indexed in SQLite
- Demo login (local only) and portal with tasks + chart gallery rendered from fixtures
- Health endpoint and a curl-based smoke test
- Podman + Caddy local stack
- SQLite locally; Firestore in production; Postgres available via `DATABASE_URL`
- GitHub Actions CI and automatic Cloud Run deployment on merge to `main`

## Quickstart without containers

```sh
make install
make test
make run
```

`make run` uses `scripts/serve.py`, which creates a dual-stack socket so both
`*.localhost` (IPv6 on this machine) and `127.0.0.1` work. Use `make run-ipv4`
if you prefer a plain IPv4 uvicorn bind with reload.

Open:

- <http://localhost:8080/> — tenant chooser
- <http://coyoacan.localhost:8080/> — clinic landing
- <http://migracion.localhost:8080/> — NGO landing
- <http://coyoacan.localhost:8080/terminal> — terminal
- <http://coyoacan.localhost:8080/portal> — portal

If `*.localhost` does not resolve in your browser, add:

```text
127.0.0.1 coyoacan.localhost migracion.localhost
```

to `/etc/hosts`. On this machine the names resolve to IPv6 (`::1`); the `/etc/hosts` entry is the reliable fallback.

### Smoke test

With the server running:

```sh
make smoke
```

The smoke script needs `jq` and `curl`.

## Quickstart with Podman

```sh
sudo apt install -y podman podman-compose
podman compose -f compose.yaml up --build -d
podman compose -f compose.yaml ps
```

The stack publishes Caddy on host port **8080** to avoid rootless port 80 restrictions:

```text
http://coyoacan.localhost:8080/
http://migracion.localhost:8080/
```

Stop it with:

```sh
podman compose -f compose.yaml down
```

To use HTTPS locally later, add `tls internal` to the Caddy site and map `8443:443`, then trust Caddy's local CA. The first milestone intentionally stays on HTTP.

## Architecture

```text
Browser
  │  Host: coyoacan.localhost / migracion.localhost
  ▼
Caddy :80  ──►  FastAPI app :8080
                  ├── Jinja2 templates (landing, terminal, portal)
                  ├── SQLite (sessions, visitors, leads, tasks, users)
                  ├── local telemetry JSONL (data/telemetry/...)
                  └── JSON fixtures (tenants, charts, corridors)
```

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Health + tenant list + DB ping |
| GET | `/` | Tenant landing page; `localhost` shows a chooser |
| GET | `/terminal` | Terminal onboarding |
| GET | `/portal` | Tasks + chart gallery |
| POST | `/api/session/init` | Session, visitor cookie, familiarity score |
| POST | `/api/session/coc` | Record code-of-conduct acceptance |
| POST | `/api/demo/login` | Local-only demo login |
| GET | `/api/tasks` | Authenticated fixture tasks |
| GET | `/api/charts` | Authenticated fixture charts + corridors |
| POST | `/api/leads` | Store a lead with consent + UTMs |
| POST | `/api/telemetry` | Store a telemetry batch |

### Fixtures

- `fixtures/tenants.json` — branding, landing copy, rooms, tasks, demo tenant hosts
- `fixtures/charts.json` — clinic and NGO chart datasets
- `fixtures/corridors.json` — synthetic origin/destination corridors
- `fixtures/demo_users.json` — demo accounts seeded into SQLite

Edit the JSON and restart the app (or delete `data/app.sqlite3` to reseed tasks/users) to change the demo.

## Deployment

GitHub Actions is configured for:

- **CI** on pull requests and `main`: tests plus a container build.
- **Production deploy** on every push to `main` (including a merged PR): tests,
  build and push to Artifact Registry, then deploy to Cloud Run.

Production uses Firestore Native for sessions, users, tasks, and leads, which
keeps an MVP inside the Firestore free tier. Local development keeps the SQLite
default. Postgres via `DATABASE_URL` remains available for other environments.
The deployment workflow uses Workload Identity Federation; no GCP JSON keys are
stored in GitHub.

See [`docs/deploy-gcp.md`](docs/deploy-gcp.md) for the one-time GCP, Firestore,
Secret Manager, WIF, and Cloudflare setup. The deploy job is skipped until all
required repository variables are present, so merging before setup will run CI
but will not attempt a broken production deploy.

Current target:

```text
Project:           urdaibayc-437101
Artifact Registry: us / home-sweet-home
Cloud Run:         us-central1 / home-sweet-home
Firestore:         nam5 (US multi-region)
```

```sh
# configure repository variables after creating the GCP resources
./scripts/configure-github-deploy.sh

# first deploy / manual redeploy
gh workflow run deploy.yml
```

Required repository variables:

```text
GCP_PROJECT_ID
ARTIFACT_REGION        # us (multi-region)
CLOUD_RUN_REGION       # us-central1
ARTIFACT_REPO
CLOUD_RUN_SERVICE
CLOUD_RUN_SERVICE_ACCOUNT
GCP_WORKLOAD_IDENTITY_PROVIDER
GCP_DEPLOY_SERVICE_ACCOUNT
```

## Local vs production behavior

- `ENV=local` enables the demo login and bypasses the origin-secret check.
- Outside `ENV=local`, `ORIGIN_SECRET` and `IP_HASH_SECRET` are required, and requests without `X-Origin-Secret` are rejected.
- `FIRESTORE_PROJECT` selects Firestore in production.
- `DATABASE_URL` selects Postgres when you want the SQLAlchemy/Postgres path; without either setting the app uses local SQLite.
- Demo login is disabled unless `ENV=local` **and** `DEMO_MODE=1`.
- Cookies are `HttpOnly` and `SameSite=Lax`; `Secure` is enabled outside local.
- Telemetry events drop keys named `password`, `passphrase`, `value`, `input`, `email`, `text`, and `secret` before writing.
- IP addresses are stored only as HMAC-SHA256 hashes.

## Local pipelines (Cloudflare Logpush + LGTM)

The `local_pipelines` branch adds a local Cloudflare HTTP request ingestion
worker and a Grafana LGTM stack:

```sh
make pipelines-up     # separate Compose project: lgtm + cf-worker only
make pipelines-wait   # wait for Grafana, Prometheus, and OTLP readiness
make pipelines-logs
make pipeline-once    # one-shot ingest of the synthetic fixture
make pipelines-down
```

- Grafana: <http://127.0.0.1:3000> (`admin` / `admin` locally)
- Prometheus: <http://127.0.0.1:9090>
- OTLP HTTP: `http://127.0.0.1:4318`

The worker reads `fixtures/cloudflare/http_requests.ndjson`, writes SQLite
(`data/cf.sqlite3` locally, or the `pipeline_data` volume in Compose), and
exports metrics, logs, and traces to the all-in-one `grafana/otel-lgtm`
container. The local metrics backend is Prometheus; Mimir is a production
option, not part of the local image.

See [`docs/cloudflare-logpush.md`](docs/cloudflare-logpush.md) for the BigQuery
DDL, Logpush configs, privacy rules, and local commands.

## Future integration seams

`app/adapters/base.py` describes the boundaries for:

- `SessionStore` → Firestore
- `TelemetrySink` → GCS or MinIO
- `LeadStore` → BigQuery
- `AuthProvider` → Firebase / Telegram / WhatsApp
- `AnalyticsProvider` → BigQuery
- `GraphProvider` → Neo4j

The current implementations are SQLite (`app/store.py`) and local JSONL (`app/telemetry.py`).

## Roadmap

- [x] Add a local Cloudflare Logpush ingestion worker
- [x] Add a local LGTM stack with provisioned Grafana dashboards
- [x] Add BigQuery DDL and Logpush field configs for `http_requests`
- [x] Add CI and automatic Cloud Run deployment on merge to `main`
- [x] Add optional Postgres support via `DATABASE_URL`
- [ ] Add a Firestore schema/versioning strategy before document-shape changes
- [ ] Add a real Logpush HTTP receiver (next branch)
- [ ] Replace fixture charts with BigQuery pre-aggregated views
- [ ] Add MinIO for S3-compatible telemetry during local development
- [ ] Add Firestore emulator parity for sessions/profiles
- [ ] Add real clinic lead notifications (WhatsApp/email)
- [ ] Add authenticated admin/task management
- [ ] Add Neo4j for corridor and behavior graphs
- [ ] Add Playwright end-to-end tests
- [ ] Add Cloud Run + Cloudflare deployment

## Important scope boundaries

- Clinic scope is **lead generation only**: no booking, availability, deposits, or payments yet.
- The public landing page stays at `/` for SEO; the terminal is at `/terminal`.
- Behavioral profiling and telemetry must not be used for access decisions. Real deployments need consent, retention, and a privacy review before collecting data from vulnerable users.
- The code-of-conduct modal is theater; a production version needs a readable, versioned acceptance record.

## Repository

Upstream: `git@github.com:urdaibayc/home_sweet_home.git`
