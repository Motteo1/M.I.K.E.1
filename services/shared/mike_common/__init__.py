"""Project Mike shared library (mike_common).

Provides:
- ``mike_common.db``       - SQLAlchemy 2.0 models for all PostgreSQL tables
- ``mike_common.schemas``  - Pydantic v2 public API contracts (ARCHITECTURE.md section 3)
- ``mike_common.approval`` - Tiered approval engine (registry + algorithm)
- ``mike_common.security`` - Argon2id, TOTP, JWT RS256, HMAC service tokens,
                             path validation, prompt-injection/entropy scanners
"""

from __future__ import annotations

__all__ = ["approval", "db", "schemas", "security", "types"]
__version__ = "1.0.0"
