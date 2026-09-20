# M.I.K.E. shared base image (P4-T01).
#
# Build once from the repository root, then build the per-service images:
#
#     docker build -t mike-base:local -f docker/base/Dockerfile .
#     docker build -t mike/api-gateway -f docker/services/api-gateway/Dockerfile .
#
# All Python services inherit from this image: same interpreter, same locked
# dependency set (uv sync --frozen), same non-root uid 10001 (§4.5 hardening
# convention), tini as PID 1 for correct signal handling.

FROM python:3.12-slim-trixie

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libpq5: runtime libs for the PostgreSQL driver.
# tini  : PID 1 (SIGTERM propagation → graceful uvicorn shutdown).
# curl  : /health probes from compose healthchecks (P4-T02).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 tini curl \
    && rm -rf /var/lib/apt/lists/*

# uv for reproducible installs from uv.lock (offline mirrors can be injected
# via build args / pip index env without changing this file).
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Dependency layer: lockfile first so source edits do not bust the cache.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Source layer. `services.shared` is the common package every service imports.
COPY services ./services
COPY alembic ./alembic
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:${PATH}"

# Non-root runtime user (uid/gid 10001 — matches the §4.5 sandbox convention;
# the builder image relies on the numeric uid so the account name is moot).
RUN groupadd -r -g 10001 mike \
    && useradd -r -u 10001 -g mike -d /mike -s /usr/sbin/nologin mike \
    && mkdir -p /mike \
    && chown mike:mike /mike

USER 10001:10001
