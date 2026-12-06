"""Public Agent 路由的认证与资源作用域。"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.api.dependencies.auth import get_db, get_required_user
from yuxi.modules.agents.scope import ActorScope
from yuxi.modules.identity.models import APIKey, User
from yuxi.modules.identity.services.public_auth import InvalidEndUserId, PublicIdentityDenied, resolve_public_user


@dataclass(frozen=True, slots=True)
class PublicAgentContext:
    """认证完成后的资源用户、凭据所有者与 APP 身份。"""

    user: User
    owner: User
    api_key: APIKey | None
    managed_app: str | None = None

    @property
    def scope(self) -> ActorScope:
        """把 HTTP 身份收敛为用例作用域。"""
        return ActorScope(
            uid=str(self.user.uid),
            app_id=self.api_key.app_id if self.api_key else self.managed_app,
            api_key_id=self.api_key.id if self.api_key else None,
            is_superadmin=self.api_key is None and self.user.role == "superadmin",
        )


async def require_public_context(
    request: Request,
    end_user_id: Annotated[str | None, Header(alias="X-End-User-Id")] = None,
    owner: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
    expected_app_id: Annotated[str | None, Header(alias="X-Expected-App-Id")] = None,
) -> PublicAgentContext:
    """将产品 JWT、本人 Key 和 APP Key 映射到各自的用户作用域。"""
    api_key = getattr(request.state, "api_key", None)
    managed_app = getattr(request.state, "managed_app", None)
    actual_app = managed_app if managed_app else (api_key.app_id if api_key else None)
    if expected_app_id is not None and actual_app != expected_app_id:
        raise HTTPException(status_code=403, detail="调用凭据和预期 APP 不匹配")
    try:
        user = await resolve_public_user(owner=owner, api_key=api_key, end_user_id=end_user_id, db=db)
    except InvalidEndUserId as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PublicIdentityDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return PublicAgentContext(user=user, owner=owner, api_key=api_key, managed_app=managed_app)
