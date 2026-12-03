# Deploy to production on merge

The repository now has:

- `.github/workflows/ci.yml` — tests and builds the container on PRs and `main`.
- `.github/workflows/deploy.yml` — on push to `main` (a merged PR), runs tests,
  pushes the image to Artifact Registry, and deploys the app to Cloud Run.

The pipeline uses **Workload Identity Federation**, so no long-lived GCP JSON
keys are stored in GitHub.

Production assumes:

- **Cloud Run** for the app container.
- **Cloud SQL for PostgreSQL** for sessions, users, tasks, and leads.
- **Secret Manager** for `ORIGIN_SECRET`, `IP_HASH_SECRET`, and `DATABASE_URL`.
- **Cloudflare** in front of Cloud Run. Cloudflare must inject
  `X-Origin-Secret`; without it the app returns 403 except for `/health`.

Caddy and the LGTM pipeline remain local-only.

## 1. Set local shell variables

```sh
export PROJECT_ID="your-gcp-project"
export PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
export REGION="us-central1"
export AR_REPO="home-sweet-home"
export SERVICE="home-sweet-home"
export SQL_INSTANCE="home-sweet-home-pg"
export DB_NAME="home_sweet_home"
export DB_USER="home_sweet_home"
export RUNTIME_SA="hsh-runner@${PROJECT_ID}.iam.gserviceaccount.com"
export DEPLOY_SA="hsh-deployer@${PROJECT_ID}.iam.gserviceaccount.com"
export GITHUB_REPO="urdaibayc/home_sweet_home"
```

## 2. Enable APIs

```sh
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  sqladmin.googleapis.com \
  secretmanager.googleapis.com \
  iamcredentials.googleapis.com \
  --project="$PROJECT_ID"
```

## 3. Create Artifact Registry

```sh
gcloud artifacts repositories create "$AR_REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="home_sweet_home images" \
  --project="$PROJECT_ID"
```

## 4. Create Cloud SQL Postgres

```sh
gcloud sql instances create "$SQL_INSTANCE" \
  --database-version=POSTGRES_16 \
  --tier=db-g1-small \
  --region="$REGION" \
  --project="$PROJECT_ID"

gcloud sql databases create "$DB_NAME" \
  --instance="$SQL_INSTANCE" \
  --project="$PROJECT_ID"

export DB_PASSWORD="$(openssl rand -hex 24)"

gcloud sql users create "$DB_USER" \
  --instance="$SQL_INSTANCE" \
  --password="$DB_PASSWORD" \
  --project="$PROJECT_ID"
```

Keep `DB_PASSWORD` for the `DATABASE_URL` step. Record the connection name:

```sh
gcloud sql instances describe "$SQL_INSTANCE" \
  --format='value(connectionName)' \
  --project="$PROJECT_ID"
```

The connection name looks like `project:region:instance`.

The app creates its tables on startup with `CREATE TABLE IF NOT EXISTS`. That is
fine for this MVP, but add Alembic migrations before making schema changes that
must preserve production data.

## 5. Create service accounts

```sh
gcloud iam service-accounts create hsh-runner \
  --display-name="home_sweet_home Cloud Run runtime" \
  --project="$PROJECT_ID"

gcloud iam service-accounts create hsh-deployer \
  --display-name="home_sweet_home GitHub deployer" \
  --project="$PROJECT_ID"
```

Grant the runtime account:

```sh
for role in \
  roles/cloudsql.client \
  roles/secretmanager.secretAccessor \
  roles/logging.logWriter \
  roles/monitoring.metricWriter
do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$RUNTIME_SA" \
    --role="$role"
done
```

Grant the deployer account:

```sh
for role in \
  roles/run.admin \
  roles/artifactregistry.writer \
  roles/secretmanager.secretAccessor
do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$DEPLOY_SA" \
    --role="$role"
done

# Let the deployer act only as the runtime service account.
gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_SA" \
  --member="serviceAccount:$DEPLOY_SA" \
  --role="roles/iam.serviceAccountUser" \
  --project="$PROJECT_ID"
```

## 6. Create Secret Manager secrets

Generate the app secrets:

```sh
ORIGIN_SECRET="$(openssl rand -hex 32)"
IP_HASH_SECRET="$(openssl rand -hex 32)"
```

The database password must be URL-encoded in `DATABASE_URL`. Example:

```sh
export CONNECTION_NAME="$(gcloud sql instances describe "$SQL_INSTANCE" --format='value(connectionName)' --project="$PROJECT_ID")"

export DATABASE_URL="$(python3 - <<'PY'
import os, urllib.parse
user = urllib.parse.quote(os.environ["DB_USER"], safe="")
password = urllib.parse.quote(os.environ["DB_PASSWORD"], safe="")
db = urllib.parse.quote(os.environ["DB_NAME"], safe="")
print(f"postgresql+psycopg://{user}:{password}@/{db}?host=/cloudsql/{os.environ['CONNECTION_NAME']}")
PY
)"
```

Create the secrets:

```sh
printf '%s' "$ORIGIN_SECRET" | gcloud secrets create origin-secret \
  --data-file=- --replication-policy=automatic --project="$PROJECT_ID"

printf '%s' "$IP_HASH_SECRET" | gcloud secrets create ip-hash-secret \
  --data-file=- --replication-policy=automatic --project="$PROJECT_ID"

printf '%s' "$DATABASE_URL" | gcloud secrets create database-url \
  --data-file=- --replication-policy=automatic --project="$PROJECT_ID"
```

If a secret already exists, add a version instead:

```sh
printf '%s' "$NEW_VALUE" | gcloud secrets versions add SECRET_NAME --data-file=-
```

## 7. Configure Workload Identity Federation

```sh
gcloud iam workload-identity-pools create github-pool \
  --location=global \
  --display-name="GitHub Actions" \
  --project="$PROJECT_ID"

gcloud iam workload-identity-pools providers create-oidc github-provider \
  --location=global \
  --workload-identity-pool=github-pool \
  --display-name="GitHub Actions" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.repository_owner=assertion.repository_owner" \
  --attribute-condition="assertion.repository == '${GITHUB_REPO}'" \
  --project="$PROJECT_ID"

gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github-pool/attribute.repository/${GITHUB_REPO}" \
  --project="$PROJECT_ID"
```

Provider resource name:

```text
projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/github-pool/providers/github-provider
```

## 8. Configure GitHub variables

Run from the repository root:

```sh
GCP_PROJECT_ID="$PROJECT_ID" \
GCP_REGION="$REGION" \
ARTIFACT_REPO="$AR_REPO" \
CLOUD_RUN_SERVICE="$SERVICE" \
CLOUD_SQL_CONNECTION_NAME="$CONNECTION_NAME" \
CLOUD_RUN_SERVICE_ACCOUNT="$RUNTIME_SA" \
GCP_WORKLOAD_IDENTITY_PROVIDER="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github-pool/providers/github-provider" \
GCP_DEPLOY_SERVICE_ACCOUNT="$DEPLOY_SA" \
./scripts/configure-github-deploy.sh
```

Verify:

```sh
gh variable list
```

No GCP keys are stored in GitHub. The workflow obtains short-lived credentials
through Workload Identity Federation.

## 9. Cloudflare origin secret

Cloud Run accepts public traffic because the deploy uses
`--allow-unauthenticated`, but the app rejects requests without the origin
header in production.

Add a Cloudflare Transform Rule for the production hostnames:

```text
Set header X-Origin-Secret to the value stored in Secret Manager as origin-secret.
```

Then map the custom domains (`coyoacan.urdaibayc.com`,
`migracion.urdaibayc.com`) to Cloud Run and configure TLS in Cloudflare.

Without this header:

- `/health` still works.
- Every other path returns `403 Direct origin access denied`.

## 10. First deploy

Run manually once:

```sh
gh workflow run deploy.yml
gh run watch
```

After that, every push to `main` — including a merged PR — runs tests, builds
and pushes the image, and deploys the new revision.

## Optional: require PR checks

Protect `main` and require the `CI / Test` check before merge. The deploy
workflow also runs tests, but branch protection is the earlier gate.

## Rollback

Cloud Run keeps revisions. Roll back with:

```sh
gcloud run services update-traffic "$SERVICE" \
  --to-revisions=PREVIOUS_REVISION=100 \
  --region="$REGION" \
  --project="$PROJECT_ID"
```

List revisions:

```sh
gcloud run revisions list --service="$SERVICE" --region="$REGION" --project="$PROJECT_ID"
```

## Known production gaps

- Telemetry batches still write to local `/tmp` in Cloud Run and are ephemeral.
  Move them to GCS or BigQuery before relying on them in production.
- The app creates tables at startup. Add Alembic before schema changes that
  need migrations.
- The LGTM stack and Cloudflare Logpush worker are local-only.
