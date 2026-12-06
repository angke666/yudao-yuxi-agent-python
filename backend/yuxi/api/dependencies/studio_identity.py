"""Resolve a short-lived request-bound principal from the tenant's private Yudao service."""

import hashlib
import os
from uuid import UUID

import jwt
from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from yuxi.infrastructure.redis.manager import get_async_redis_client
from yuxi.modules.identity.models import User
from yuxi.modules.identity.oidc import OIDCConfig
from yuxi.modules.identity.repositories.oidc import OIDCRepository
from yuxi.modules.identity.services.yudao_execution import department_name, sync_department


async def verify_studio_assertion(request: Request, assertion: str, *, metering: bool = False) -> dict:
    """校验目标实例、请求路径和一次性服务委托。"""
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
            and type(claims["employee"]) is int
            and (claims["employee"] == 0 if metering else claims["employee"] > 0)
        ):
            raise denied
    except (jwt.InvalidTokenError, TypeError, ValueError) as error:
        raise denied from error
    redis = await get_async_redis_client()
    if not await redis.set(f"studio:request:{nonce}", "1", ex=40, nx=True):
        raise denied
    if metering and (claims.get("space"), claims["sub"], claims["role"]) != ("meter", "tenant-meter", "service"):
        raise denied
    return claims


async def resolve_studio_principal(request: Request, assertion: str, db: AsyncSession) -> User:
    """从可信芋道请求取得资源用户，托管模式首次访问时自动开户。"""
    claims = await verify_studio_assertion(request, assertion)
    denied = HTTPException(403, "工作台身份授权无效")
    if claims.get("managed") is True:
        space = claims.get("space")
        path = request.url.path
        if space not in {"studio", "creation", "assistant"} or claims["role"] not in {"user", "admin", "superadmin"}:
            raise denied
        if space != "studio" and (claims["role"] != "user" or not path.startswith("/api/v1/agents/")):
            raise denied
        issuer = f"urn:yudao:tenant:{claims['tenant']}"
        subject = f"{claims['employee']}:{space}"
        expected = "oidc:" + hashlib.sha256((issuer + "\0" + subject).encode()).hexdigest()
        if claims["sub"] != expected:
            raise denied
        repo = OIDCRepository(db)
        department = department_name(tenant=str(claims["tenant"]), employee=str(claims["employee"]), department=claims.get("department"))
        config = OIDCConfig(issuer_url=issuer, default_department=department)
        await repo.lock_provider(issuer)
        _, user = await repo.resolve_user(config, {"sub": subject}, {"name": f"员工 {claims['employee']}"})
        if user.uid != expected or user.role != "user":
            raise denied
        await sync_department(db, user, department)
        await db.commit()
        # 角色上限仅作用于当前请求。避免 ORM 将代理的工作台权限写入本地账号。
        db.info["yudao_principal"] = (user.uid, claims["role"])
        set_committed_value(user, "role", claims["role"])
        if space != "studio":
            request.state.managed_app = space
            request.state.app_id = space
    else:
        user = await db.scalar(select(User).where(User.uid == claims["sub"], User.user_kind == "human", User.is_deleted == 0))
        if user is None or user.role != claims["role"] or user.is_login_locked():
            raise denied
    request.state.studio_prompt_write = claims.get("prompt_write") is True
    request.state.studio_employee_id = claims["employee"]
    return user
