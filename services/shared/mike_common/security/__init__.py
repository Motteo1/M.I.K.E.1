"""Security primitives for Project Mike.

Provides:
- ``passwords``     — Argon2id password hashing (m=64MB, t=3, p=4)
- ``jwt_manager``   — RS256 JWT access/refresh tokens with IP/UA binding
- ``service_tokens`` — HMAC-signed inter-service tokens with ±30s window
- ``totp``          — TOTP provisioning and verification (±1 window, scratch codes)
- ``path_validator`` — Path traversal / symlink / null-byte blocking
- ``prompt_injection`` — §4.4 5-layer LLM injection defenses (L1/L2/L3/L4/L5)
"""

from __future__ import annotations

__all__ = [
    "jwt_manager",
    "passwords",
    "path_validator",
    "prompt_injection",
    "service_tokens",
    "totp",
]
