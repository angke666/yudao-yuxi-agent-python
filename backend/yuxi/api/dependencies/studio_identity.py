"""Resolve a short-lived request-bound principal from the tenant's private Yudao service."""

from uuid import UUID

import jwt
from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.infrastructure.redis.manager import get_async_redis_client
from yuxi.infrastructure.runtime_settings import get_studio_bridge_settings
from yuxi.modules.identity.models import User
from yuxi.modules.identity.repositories.users import DELEGATED_PRINCIPAL, apply_delegated_role
from yuxi.modules.identity.services.yudao_execution import managed_uid, provision_managed_employee
from yuxi.shared.errors import PermissionDeniedError


async def verify_studio_assertion(request: Request, assertion: str, *, metering: bool = False) -> dict:
    """校验目标实例、请求路径和一次性服务委托。"""
    settings = get_studio_bridge_settings()
    denied = HTTPException(403, "工作台身份授权无效")
    if settings is None:
        raise denied
    # 计量与员工委托使用不同密钥：任一密钥泄露都不能冒充另一类调用。
    secret = settings.meter_key if metering else settings.signing_key
    tenant, instance = settings.tenant_id, settings.instance_id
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
        if claims["sub"] != managed_uid(f"urn:yudao:tenant:{claims['tenant']}", f"{claims['employee']}:{space}"):
            raise denied
        try:
            user = await provision_managed_employee(
                db, tenant=claims["tenant"], employee=claims["employee"], space=space, department=claims.get("department")
            )
        except PermissionDeniedError as exc:
            raise denied from exc
        # 角色上限仅作用于当前请求；会话内任何重新加载都由仓储层的加载事件套回，且不会写入本地账号。
        db.info[DELEGATED_PRINCIPAL] = (user.uid, claims["role"])
        apply_delegated_role(db.sync_session, user)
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
