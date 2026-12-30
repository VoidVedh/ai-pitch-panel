.PHONY: setup dev sample test test-py test-js test-e2e backup tls docker-up docker-down

PYTHON ?= .venv/bin/python
MODEL ?= qwen2.5:3b
ALLOWED_HOSTS ?= localhost,127.0.0.1

setup:
	python3.12 -m venv .venv
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -r requirements.txt
	.venv/bin/playwright install chromium
	$(PYTHON) scripts/fetch_assets.py

dev:
	ALLOWED_HOSTS=$(ALLOWED_HOSTS) MODEL=$(MODEL) .venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000 --reload

sample:
	.venv/bin/uvicorn sample_app.main:app --host 127.0.0.1 --port 8001

test: test-js test-py

test-js:
	node --test tests/test_frontend_phase1.mjs tests/test_phase6_coaching.mjs

test-py:
	$(PYTHON) -m pytest -v -m "not e2e"

test-e2e:
	MODEL=$(MODEL) $(PYTHON) -m pytest -v -m e2e

backup:
	./scripts/backup.sh

tls:
	./scripts/generate_local_tls.sh certs localhost

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down
