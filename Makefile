# Project Mike — root Makefile (uv toolchain)
# P2-T01 scaffolding targets. Phase 4 adds docker/setup targets.

.PHONY: help sync lint format typecheck test test-unit test-docker coverage security clean

help:
	@echo "Project Mike (uv toolchain)"
	@echo "  make sync        - uv sync (workspace + dev group)"
	@echo "  make lint        - ruff check over services/ and tests/"
	@echo "  make format      - ruff format (check-only fixes applied)"
	@echo "  make typecheck   - mypy --strict over services/"
	@echo "  make test        - unit tests (docker tests deselected)"
	@echo "  make test-docker - integration tests requiring a Docker runtime"
	@echo "  make coverage    - pytest with coverage gate (fail_under=95)"
	@echo "  make security    - bandit scan over services/"

sync:
	uv sync

lint:
	uv run ruff check services tests

format:
	uv run ruff check --fix services tests
	uv run ruff format services tests

typecheck:
	uv run mypy services

test:
	uv run pytest tests -m "not docker"

test-docker:
	uv run pytest tests -m docker

coverage:
	uv run pytest tests -m "not docker" --cov --cov-report=term-missing

security:
	uv run bandit -r services -x services/shared/mike_common/migrations --severity-level high

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov dist build
	find services tests -type d -name __pycache__ -prune -exec rm -rf {} +
