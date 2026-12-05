"""Resolve a short-lived request-bound principal from the tenant's private Yudao service."""

import os
from uuid import UUID

import jwt
from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.infrastructure.redis.manager import get_async_redis_client
from yuxi.modules.identity.models import User


async def resolve_studio_principal(request: Request, assertion: str, db: AsyncSession) -> User:
    secret = os.environ.get("YUXI_STUDIO_SIGNING_KEY", "")
    tenant = os.environ.get("YUXI_STUDIO_TENANT_ID", "")
    instance = os.environ.get("YUXI_INSTANCE_ID", "")
    denied = HTTPException(403, "工作台身份授权无效")
    if len(secret) < 32 or not tenant or not instance:
        raise denied
    target = request.scope["raw_path"].decode("ascii")
    if request.scope["query_string"]:
        target += "?" + request.scope["query_string"].decode("ascii")
    try:
        claims = jwt.decode(
            assertion,
            secret,
            algorithms=["HS256"],
            audience="yuxi-studio:" + instance,
            issuer="yudao-studio",
            options={"require": ["sub", "iat", "exp", "aud", "iss", "tenant", "employee", "role", "method", "target", "jti"]},
            leeway=2,
        )
        nonce = str(UUID(claims["jti"]))
        if not (
            0 < claims["exp"] - claims["iat"] <= 30
            and str(claims["tenant"]) == tenant
            and claims["method"] == request.method
            and claims["target"] == target
            and isinstance(claims["employee"], int)
            and claims["employee"] > 0
        ):
            raise denied
    except (jwt.InvalidTokenError, TypeError, ValueError) as error:
        raise denied from error
    redis = await get_async_redis_client()
    if not await redis.set(f"studio:request:{nonce}", "1", ex=40, nx=True):
        raise denied
    user = await db.scalar(select(User).where(User.uid == claims["sub"], User.user_kind == "human", User.is_deleted == 0))
    if user is None or user.role != claims["role"] or user.is_login_locked():
        raise denied
    request.state.studio_prompt_write = claims.get("prompt_write") is True
    request.state.studio_employee_id = claims["employee"]
    return user
