# Deploy to production on merge

The repository has:

- `.github/workflows/ci.yml` — tests, Postgres/Firestore integration tests, and a
  container build on PRs and `main`.
- `.github/workflows/deploy.yml` — on push to `main` (a merged PR), runs tests,
  pushes the image to Artifact Registry, and deploys the app to Cloud Run.

Production uses:

- **Cloud Run** for the app.
- **Firestore Native** for sessions, users, tasks, and leads. This stays inside
  the Firestore free tier for an MVP: 1 GiB storage, 50k reads/day, 20k
  writes/day.
- **Secret Manager** for `ORIGIN_SECRET` and `IP_HASH_SECRET`.
- **Cloudflare** in front of Cloud Run. Cloudflare must inject
  `X-Origin-Secret`; without it the app returns 403 except for `/health`.

Local development still uses SQLite. Postgres via `DATABASE_URL` remains
available for other environments.

## Region choice

Cloud Run is regional, so “US multi-region” works for Artifact Registry and
Firestore but not for Cloud Run itself.

This setup uses:

```text
Artifact Registry: us        (multi-region)
Cloud Run:         us-central1
Firestore:         nam5      (US multi-region)
```

## 1. Set local shell variables

```sh
export PROJECT_ID="urdaibayc-437101"
export PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
export ARTIFACT_REGION="us"
export CLOUD_RUN_REGION="us-central1"
export AR_REPO="home-sweet-home"
export SERVICE="home-sweet-home"
export RUNTIME_SA="hsh-runner@${PROJECT_ID}.iam.gserviceaccount.com"
export DEPLOY_SA="hsh-deployer@${PROJECT_ID}.iam.gserviceaccount.com"
export GITHUB_REPO="urdaibayc/home_sweet_home"
```

## 2. Enable APIs

```sh
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  firestore.googleapis.com \
  secretmanager.googleapis.com \
  iamcredentials.googleapis.com \
  --project="$PROJECT_ID"
```

## 3. Create Artifact Registry

```sh
gcloud artifacts repositories create "$AR_REPO" \
  --repository-format=docker \
  --location="$ARTIFACT_REGION" \
  --description="home_sweet_home images" \
  --project="$PROJECT_ID"
```

## 4. Create Firestore

```sh
gcloud firestore databases create \
  --location=nam5 \
  --type=firestore-native \
  --project="$PROJECT_ID"
```

If the default Firestore database already exists, skip this step.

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
  roles/datastore.user \
  roles/artifactregistry.reader \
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

gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_SA" \
  --member="serviceAccount:$DEPLOY_SA" \
  --role="roles/iam.serviceAccountUser" \
  --project="$PROJECT_ID"
```

## 6. Create Secret Manager secrets

```sh
ORIGIN_SECRET="$(openssl rand -hex 32)"
IP_HASH_SECRET="$(openssl rand -hex 32)"

printf '%s' "$ORIGIN_SECRET" | gcloud secrets create origin-secret \
  --data-file=- --replication-policy=automatic --project="$PROJECT_ID"

printf '%s' "$IP_HASH_SECRET" | gcloud secrets create ip-hash-secret \
  --data-file=- --replication-policy=automatic --project="$PROJECT_ID"
```

If a secret already exists:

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

```sh
GCP_PROJECT_ID="$PROJECT_ID" \
ARTIFACT_REGION="$ARTIFACT_REGION" \
CLOUD_RUN_REGION="$CLOUD_RUN_REGION" \
ARTIFACT_REPO="$AR_REPO" \
CLOUD_RUN_SERVICE="$SERVICE" \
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

## Optional: Postgres instead of Firestore

The app still supports Postgres through `DATABASE_URL` and the SQLAlchemy
store. If you later move sessions/leads to Cloud SQL or an external Postgres,
add the connection string as a Secret Manager secret and pass it through the
deploy workflow. Firestore is the free-tier default for this repo.

## Rollback

Cloud Run keeps revisions. Roll back with:

```sh
gcloud run services update-traffic "$SERVICE" \
  --to-revisions=PREVIOUS_REVISION=100 \
  --region="$CLOUD_RUN_REGION" \
  --project="$PROJECT_ID"
```

List revisions:

```sh
gcloud run revisions list --service="$SERVICE" --region="$CLOUD_RUN_REGION" --project="$PROJECT_ID"
```

## Known production gaps

- Telemetry batches still write to local `/tmp` in Cloud Run and are ephemeral.
  Move them to GCS or BigQuery before relying on them in production.
- Firestore has no SQL migrations; add a schema/versioning strategy before
  changing document shapes in ways that require backfills.
- The LGTM stack and Cloudflare Logpush worker are local-only.
