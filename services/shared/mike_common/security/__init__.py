"""Security primitives for Project Mike.

Provides:
- ``passwords``     — Argon2id password hashing (m=64MB, t=3, p=4)
- ``jwt_manager``   — RS256 JWT access/refresh tokens with IP/UA binding
- ``service_tokens`` — HMAC-signed inter-service tokens with ±30s window
- ``totp``          — TOTP provisioning and verification (±1 window, scratch codes)
- ``path_validator`` — Path traversal / symlink / null-byte blocking
"""

from __future__ import annotations

__all__ = [
    "jwt_manager",
    "passwords",
    "path_validator",
    "service_tokens",
    "totp",
]
