"""E2E fixtures: reuse the integration-suite wiring (real apps + shared DB).

Conftest re-exports the integration fixtures so E2E scenarios get the same
real FastAPI apps (API GW / Docker Proxy), JWT manager, and shared SQLite
engine with all 42 tables — the only difference is scenario scope.
"""

from tests.integration.conftest import *  # noqa: F403  (re-export fixtures)
