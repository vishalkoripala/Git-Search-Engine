"""Authentication dependency for catalog administration endpoints."""

import secrets

from fastapi import Header, HTTPException, status

from app.core.config import get_settings


async def require_admin_key(x_admin_key: str | None = Header(default=None)) -> None:
    configured_key = get_settings().admin_api_key
    if configured_key is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin actions are disabled; configure ADMIN_API_KEY",
        )
    if x_admin_key is None or not secrets.compare_digest(x_admin_key, configured_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid X-Admin-Key header is required",
        )
