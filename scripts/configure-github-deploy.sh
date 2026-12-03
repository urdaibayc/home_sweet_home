#!/usr/bin/env bash
set -euo pipefail

required=(
  GCP_PROJECT_ID
  GCP_REGION
  ARTIFACT_REPO
  CLOUD_RUN_SERVICE
  CLOUD_SQL_CONNECTION_NAME
  CLOUD_RUN_SERVICE_ACCOUNT
  GCP_WORKLOAD_IDENTITY_PROVIDER
  GCP_DEPLOY_SERVICE_ACCOUNT
)

missing=()
for name in "${required[@]}"; do
  if [[ -z "${!name:-}" ]]; then
    missing+=("$name")
  fi
done

if ((${#missing[@]})); then
  echo "Missing required environment variables: ${missing[*]}" >&2
  exit 1
fi

gh auth status >/dev/null

for name in "${required[@]}"; do
  gh variable set "$name" --body "${!name}"
done

echo "GitHub Actions variables configured:"
gh variable list
