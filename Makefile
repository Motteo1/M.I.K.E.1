.PHONY: help install lint format typecheck test test-docker test-coverage clean migrate migrate-down backup restore rotate-secrets docs-merge docs-merge-check

SHELL := /bin/bash

# ── Default ───────────────────────────────────────────────────────────────────
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

# ── Development ───────────────────────────────────────────────────────────────
bootstrap: ## One-command fresh-Linux-machine bring-up: system deps → uv → locked env → validation → optional stack
	bash scripts/bootstrap.sh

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
	.venv/bin/python -m pytest tests/ -v -m "not docker" --tb=short

test-docker: ## Run all tests including Docker-dependent ones
	.venv/bin/python -m pytest tests/ -v --tb=short

# ── Docker images (P4-T01) ──────────────────────────────────────────────────

build-base: ## Build the shared hardened base image
	docker build -t mike-base:local -f docker/base/Dockerfile .

build-images: ## Build every per-service image (base first)
	docker build -t mike-base:local -f docker/base/Dockerfile .
	@for d in docker/services/*/; do \
		name=mike/`basename $$d`; \
		echo "building $$name"; \
		docker build -t $$name -f $$d/Dockerfile . || exit 1; \
	done

test-coverage: ## Run tests with coverage report
	.venv/bin/python -m pytest tests/ -v -m "not docker" \
		--cov=services/shared/mike_common \
		--cov-report=term-missing \
		--cov-report=html:htmlcov \
		--cov-fail-under=95

# ── First-build smoke (P4-T05) ───────────────────────────────────────────────
smoke: ## Full-stack smoke: registry → build → up --wait → /startup probes (needs Docker)
	bash scripts/smoke.sh

smoke-skip-build: ## Smoke with images already built (skips the build phase)
	bash scripts/smoke.sh --skip-build

# ── P5-T02 offline drill ─────────────────────────────────────────────────────
offline-drill: ## P5-T02 offline simulation: egress cut → core-4 → reconnect (needs the running stack)
	bash scripts/offline_drill.sh

# ── Database ──────────────────────────────────────────────────────────────────
# ── Backup / restore (P4-T09, §4.9) ───────────────────────────────────────
backup: ## Run the nightly backup now (age-encrypted, signed, pruned)
	bash scripts/backup.sh

restore: ## Restore a backup generation: make restore GEN=<timestamp-dir>
	bash scripts/restore.sh "${MIKE_BACKUP_ROOT:-/mike/data/backups}" "$(GEN)"

rotate-secrets: ## Rotate every generated credential (§4.8): bash setup.sh rotate-secrets
	bash setup.sh rotate-secrets

migrate: ## Run Alembic upgrade to head
	alembic upgrade head

migrate-down: ## Run Alembic downgrade one step
	alembic downgrade -1

migrate-new: ## Create a new migration (usage: make migrate-new MSG="add foo")
	alembic revision --autogenerate -m "$(MSG)"

# ── Documentation ─────────────────────────────────────────────────────────────
docs-merge: ## Regenerate the PROJECT_DOCS_*.md bundles from their sources
	.venv/bin/python scripts/merge_docs.py

docs-merge-check: ## Fail if any PROJECT_DOCS_*.md bundle has drifted from its sources
	.venv/bin/python scripts/merge_docs.py --check

# ── Cleanup ───────────────────────────────────────────────────────────────────
clean: ## Remove build artifacts, caches, coverage
	rm -rf build/ dist/ *.egg-info .pytest_cache .mypy_cache .ruff_cache htmlcov/ .coverage
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
