from __future__ import annotations

import jwt
from fastapi import Header, HTTPException, status
from jwt import PyJWKClient

from engineering_intelligence.config import get_settings
from engineering_intelligence.domain.models import Principal


def _split_csv(value: str | None) -> set[str]:
    return {item.strip() for item in (value or "").split(",") if item.strip()}


async def get_principal(
    authorization: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_groups: str | None = Header(default=None),
    x_scopes: str | None = Header(default=None),
    x_model_class: str = Header(default="enterprise"),
    x_correlation_id: str | None = Header(default=None),
) -> Principal:
    settings = get_settings()
    if settings.dev_auth_mode:
        if not x_user_id:
            raise HTTPException(status_code=401, detail="X-User-Id is required in development mode")
        return Principal(
            user_id=x_user_id,
            groups=_split_csv(x_groups),
            scopes=_split_csv(x_scopes),
            model_class=x_model_class,
            correlation_id=x_correlation_id or Principal(user_id=x_user_id).correlation_id,
        )

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    if not settings.jwt_jwks_url:
        raise HTTPException(status_code=500, detail="JWT_JWKS_URL is not configured")

    token = authorization.removeprefix("Bearer ").strip()
    try:
        signing_key = PyJWKClient(settings.jwt_jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer or None,
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid access token") from exc

    return Principal(
        user_id=str(claims.get("sub")),
        groups=set(claims.get("groups", [])),
        scopes=set(str(claims.get("scope", "")).split()),
        model_class=claims.get("model_class", "enterprise"),
        correlation_id=x_correlation_id or str(claims.get("jti", "unknown")),
    )
