.PHONY: help install lint format typecheck test test-docker test-coverage clean migrate migrate-down

SHELL := /bin/bash

# ── Default ───────────────────────────────────────────────────────────────────
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

# ── Development ───────────────────────────────────────────────────────────────
install: ## Install all dependencies (editable)
	pip install -e ".[dev,docker]"

lint: ## Run ruff linter
	.venv/bin/python -m ruff check services/ tests/

format: ## Auto-format code
	ruff format services/ tests/

typecheck: ## Run mypy strict type checking (services + tests)
	MYPYPATH=$(CURDIR)/services/shared .venv/bin/python -m mypy --explicit-package-bases services/ tests/

# ── Testing ───────────────────────────────────────────────────────────────────
test: ## Run unit tests (no Docker required)
	python -m pytest tests/ -v -m "not docker" --tb=short

test-docker: ## Run all tests including Docker-dependent ones
	python -m pytest tests/ -v --tb=short

test-coverage: ## Run tests with coverage report
	python -m pytest tests/ -v -m "not docker" \
		--cov=services/shared/mike_common \
		--cov-report=term-missing \
		--cov-report=html:htmlcov \
		--cov-fail-under=95

# ── Database ──────────────────────────────────────────────────────────────────
migrate: ## Run Alembic upgrade to head
	alembic upgrade head

migrate-down: ## Run Alembic downgrade one step
	alembic downgrade -1

migrate-new: ## Create a new migration (usage: make migrate-new MSG="add foo")
	alembic revision --autogenerate -m "$(MSG)"

# ── Cleanup ───────────────────────────────────────────────────────────────────
clean: ## Remove build artifacts, caches, coverage
	rm -rf build/ dist/ *.egg-info .pytest_cache .mypy_cache .ruff_cache htmlcov/ .coverage
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
