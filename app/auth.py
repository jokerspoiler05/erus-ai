"""API-key authentication.

Clients send `Authorization: Bearer <key>` or `X-API-Key: <key>`. Keys are listed
in ERUS_API_KEYS. Each key's jobs are private to it: the owner stored on a job is
a hash of the key, never the key itself.
"""

from __future__ import annotations

import hashlib
import hmac

from fastapi import Header, HTTPException, status

from app import config

ANONYMOUS_OWNER = "anonymous"


def _owner_for(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:32]


async def require_api_key(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    """Return the caller's owner id, or raise 401/503."""
    settings = config.settings
    if settings.auth_disabled:
        return ANONYMOUS_OWNER
    if not settings.api_keys:
        # Fail closed: an unconfigured deployment must not spend provider credits for anyone.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Server authentication is not configured")

    supplied = x_api_key
    if not supplied and authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer":
            supplied = token.strip()
    if not supplied:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing API key", headers={"WWW-Authenticate": "Bearer"})

    for key in settings.api_keys:
        if hmac.compare_digest(supplied.encode(), key.encode()):
            return _owner_for(key)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key", headers={"WWW-Authenticate": "Bearer"})
