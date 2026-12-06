.PHONY: install up migrate test lint boundaries demo
install:
	pip install -r requirements-dev.txt
up:
	docker compose -f infra/docker-compose.yml up -d
migrate:
	cd database/migrations && alembic -c alembic.ini upgrade head
test:
	pytest -q
lint:
	ruff check .
boundaries:
	python tools/architecture-check/check_boundaries.py
demo:
	pytest -k scenario -v
