.PHONY: install test run smoke podman-up podman-down clean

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

clean:
	rm -rf data .venv __pycache__ .pytest_cache
