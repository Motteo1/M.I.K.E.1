"""Docker Proxy API — strict allowlist of 4 operations (P2-T08).

ARCHITECTURE.md §4.5: the only container that may touch the host Docker
daemon.  Exposes exactly four endpoints to Builder + API GW on the
``sandbox`` network; everything else returns 403 and is audit-logged.
State-changing operations (run/stop/push) require a one-time
``approval_token`` matching an approved ``approval_request`` row (§4.6
approval-token flow semantics).
"""

from .main import create_app

__all__ = ["create_app"]
