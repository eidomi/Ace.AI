"""JWT verification and user extraction.

Supports RS256 JWT verification with a public key file.
In dev mode (no JWT_PUBLIC_KEY_PATH set), bypasses verification
and returns a dev user for rapid iteration.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import jwt
import structlog
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ai_gateway.config import settings

logger = structlog.get_logger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)

# Cache the public key after first load
_public_key_cache: str | None = None


@dataclass(frozen=True)
class User:
    """Authenticated user extracted from JWT claims."""

    id: str
    email: str
    tier: str  # "free" | "pro" | "enterprise"
    display_name: str = ""


def _load_public_key() -> str | None:
    """Load RSA public key from file path. Returns None if not configured."""
    global _public_key_cache
    if _public_key_cache is not None:
        return _public_key_cache

    key_path = settings.jwt_public_key_path
    if not key_path:
        return None

    path = Path(key_path)
    if not path.exists():
        logger.warning("jwt_public_key_path configured but file not found", path=key_path)
        return None

    _public_key_cache = path.read_text()
    logger.info("Loaded JWT public key", path=key_path)
    return _public_key_cache


def _verify_token(token: str) -> dict:
    """Verify and decode a JWT token.

    Raises:
        HTTPException: If the token is invalid, expired, or has wrong claims.
    """
    public_key = _load_public_key()
    if public_key is None:
        raise HTTPException(
            status_code=500,
            detail="JWT verification not configured",
        )

    try:
        payload = jwt.decode(
            token,
            public_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["sub", "email", "exp", "iss", "aud"]},
        )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidAudienceError:
        raise HTTPException(status_code=401, detail="Invalid token audience")
    except jwt.InvalidIssuerError:
        raise HTTPException(status_code=401, detail="Invalid token issuer")
    except jwt.PyJWTError as exc:
        logger.warning("JWT verification failed", error=str(exc))
        raise HTTPException(status_code=401, detail="Invalid token")


def _dev_user() -> User:
    """Return a development user when JWT is not configured."""
    return User(
        id="dev-user-001",
        email="dev@ace.local",
        tier="pro",
        display_name="Dev User",
    )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> User:
    """FastAPI dependency: extract and verify the authenticated user.

    In dev mode (no JWT_PUBLIC_KEY_PATH), returns a static dev user
    to allow testing without a running user-service.
    """
    # Dev mode bypass: no public key configured
    if not settings.jwt_public_key_path:
        user = _dev_user()
        request.state.user_id = user.id
        return user

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authorization header required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = _verify_token(credentials.credentials)

    user = User(
        id=payload["sub"],
        email=payload["email"],
        tier=payload.get("tier", "free"),
        display_name=payload.get("name", ""),
    )

    # Store user_id on request state for downstream middleware
    request.state.user_id = user.id

    return user


__all__ = ["User", "get_current_user"]
