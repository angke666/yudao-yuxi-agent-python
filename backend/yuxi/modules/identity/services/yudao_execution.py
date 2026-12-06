"""在模型及工具执行边界复查芋道托管主体。"""

import hmac
import os
import time
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from yuxi.modules.identity.models import Department, OIDCIdentity
from yuxi.shared.errors import PermissionDeniedError


def department_name(tenant: str, employee: str, department: int) -> str:
    """未分部门的员工使用个人范围，避免在一个默认部门内共享数据。"""
    if type(department) is not int or department < 0:
        raise PermissionDeniedError("芋道部门无效")
    return f"YD-{tenant}-D{department}" if department else f"YD-{tenant}-U{employee}"


async def sync_department(db, user, name: str) -> None:
    """业务部门来源为 System，资源检查读取当前引擎引用。"""
    ident = await db.scalar(select(Department.id).where(Department.name == name))
    if ident is None:
        await db.execute(insert(Department).values(name=name, description="芋道组织").on_conflict_do_nothing(index_elements=["name"]))
        ident = await db.scalar(select(Department.id).where(Department.name == name))
    if user.department_id != ident:
        user.department_id = ident
        await db.flush()


async def require_managed_execution(db, user, run) -> bool:
    """原生 OIDC 用户沿用自身认证，芋道用户以实例签名回查当前业务权限。"""
    if user is None or user.is_deleted or user.is_login_locked():
        raise PermissionDeniedError("执行主体已停用")
    identity = await db.scalar(
        select(OIDCIdentity).where(
            OIDCIdentity.user_id == user.id,
            OIDCIdentity.issuer.like("urn:yudao:tenant:%"),
        )
    )
    if identity is None:
        return False
    tenant = os.getenv("YUXI_STUDIO_TENANT_ID", "")
    secret = os.getenv("YUXI_YUDAO_AUTHZ_KEY", "")
    url = os.getenv("YUXI_YUDAO_AUTHZ_URL", "")
    instance = os.getenv("YUXI_INSTANCE_ID", "")
    if identity.issuer != f"urn:yudao:tenant:{tenant}" or not url or len(secret) < 32 or not instance:
        raise PermissionDeniedError("芋道执行授权配置不可用")
    employee, space = identity.subject.split(":", 1)
    if space == "studio" and run is not None and run.source == "scheduled_agent":
        space = "schedules"
    nonce = str(uuid4())
    expires = int(time.time()) + 20
    message = "\n".join(("yudao-run-authorization-v1", instance, tenant, employee, space, nonce, str(expires)))
    signature = hmac.digest(secret.encode(), message.encode(), "sha256").hex()
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        response = await client.post(
            url,
            headers={"X-Yudao-Run-Signature": signature, "tenant-id": tenant},
            json={"tenant": int(tenant), "employee": int(employee), "space": space, "nonce": nonce, "expires": expires},
        )
    response.raise_for_status()
    result = response.json()
    decision = result.get("data") or {}
    if result.get("code") != 0 or decision.get("allowed") is not True:
        raise PermissionDeniedError("芋道已撤销当前员工的执行权限")
    await sync_department(db, user, department_name(tenant, employee, decision.get("department") or 0))
    return True
