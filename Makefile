.PHONY: up down logs test demo seed build clean

up:
	docker compose up -d

up-build:
	docker compose up -d --build

down:
	docker compose down

down-clean:
	docker compose down -v --rmi local

logs:
	docker compose logs -f

logs-ai:
	docker compose logs -f ai-gateway

logs-user:
	docker compose logs -f user-service

logs-telemetry:
	docker compose logs -f telemetry

logs-consumer:
	docker compose logs -f event-consumer

build:
	docker compose build

test: test-ai test-user test-telemetry

test-ai:
	@echo "=== AI Gateway Tests ==="
	docker run --rm -v $(PWD)/services/ai-gateway:/app -w /app python:3.12-slim \
		sh -c "pip install -q pytest pytest-asyncio redis pydantic-settings structlog PyJWT cryptography httpx fastapi 2>/dev/null && PYTHONPATH=src pytest tests/ -v"

test-user:
	@echo "=== User Service Tests ==="
	docker run --rm -v $(PWD)/services/user-service:/app -w /app golang:1.22-alpine \
		sh -c "go mod tidy && go test ./tests/... -v"

test-telemetry:
	@echo "=== Telemetry Ingestion Tests ==="
	docker run --rm -v $(PWD)/services/telemetry-ingestion:/app -w /app golang:1.22-alpine \
		sh -c "go mod tidy && go test ./tests/... -v"

demo:
	bash scripts/demo.sh

seed:
	pip install -q redis 2>/dev/null; python3 scripts/seed_data.py

ps:
	docker compose ps

health:
	@echo "=== Nginx ===" && curl -s http://localhost/health 2>/dev/null | python3 -m json.tool || echo "DOWN"
	@echo "=== AI Gateway ===" && curl -s http://localhost/v1/ai/health 2>/dev/null | python3 -m json.tool || echo "DOWN"
	@echo "=== User Service ===" && curl -s http://localhost/v1/auth/health 2>/dev/null | python3 -m json.tool || echo "DOWN"
	@echo "=== Telemetry ===" && curl -s http://localhost:8081/internal/health 2>/dev/null | python3 -m json.tool || echo "DOWN"

clean:
	docker compose down -v --rmi local
