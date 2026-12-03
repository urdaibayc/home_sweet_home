PIPELINE_COMPOSE = podman compose -p home_sweet_home_pipelines -f compose.pipelines.yaml

.PHONY: install test run smoke podman-up podman-down clean pipelines-up pipelines-down pipelines-logs pipelines-wait pipeline-once pipeline-test cf-fixture

install:
	uv venv .venv
	uv pip install --python .venv/bin/python -r requirements-dev.txt

test:
	.venv/bin/python -m pytest -q

run:
	ENV=local DATA_DIR=./data .venv/bin/python scripts/serve.py

run-ipv4:
	ENV=local DATA_DIR=./data .venv/bin/uvicorn app.asgi:app --host 127.0.0.1 --port 8080 --reload

smoke:
	BASE_URL=$${BASE_URL:-http://127.0.0.1:8080} ./scripts/smoke.sh

podman-up:
	podman compose -f compose.yaml up --build -d

podman-down:
	podman compose -f compose.yaml down

## Start only the local observability pipeline: LGTM + Cloudflare worker.
pipelines-up:
	$(PIPELINE_COMPOSE) up --build -d

pipelines-down:
	$(PIPELINE_COMPOSE) down

pipelines-logs:
	$(PIPELINE_COMPOSE) logs -f cf-worker

pipelines-wait:
	.venv/bin/python scripts/wait_for_lgtm.py

## One-shot ingest of the synthetic Cloudflare fixture inside the running worker.
pipeline-once:
	$(PIPELINE_COMPOSE) exec cf-worker python -m cf_logpush.worker --once /inbox/http_requests.ndjson

pipeline-test:
	.venv/bin/python -m pytest -q tests/test_cf_logpush.py

cf-fixture:
	.venv/bin/python scripts/generate_cf_fixture.py

clean:
	rm -rf data .venv __pycache__ .pytest_cache
