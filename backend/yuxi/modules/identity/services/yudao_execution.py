"""在模型及工具执行边界复查芋道托管主体。"""

import asyncio
import hashlib
import hmac
import time
from uuid import uuid4

import httpx
from sqlalchemy import select

from yuxi.infrastructure.runtime_settings import StudioBridgeSettings, get_studio_bridge_settings
from yuxi.modules.identity.models import OIDCIdentity
from yuxi.modules.identity.repositories.departments import DepartmentRepository
from yuxi.shared.errors import PermissionDeniedError

AUTHZ_RETRY_DELAYS = (0.2, 0.8)
SIGNATURE_REJECTED = 403
AUTHZ_TIMEOUT_SECONDS = 5

# 只缓存允许结果：键为 (实例, 租户, 员工, 空间)，值为 (过期时刻, 部门)。
_allowed: dict[tuple[str, str, str, str], tuple[float, int]] = {}
_client: httpx.AsyncClient | None = None
_client_loop: asyncio.AbstractEventLoop | None = None


class AuthorizationUnavailableError(PermissionDeniedError):
    """芋道授权服务不可达或应答无效；执行仍按拒绝处理，但与撤权区分。"""


def department_name(tenant: str, employee: str, department: int) -> str:
    """未分部门的员工使用个人范围，避免在一个默认部门内共享数据。"""
    if type(department) is not int or department < 0:
        raise PermissionDeniedError("芋道部门无效")
    return f"YD-{tenant}-D{department}" if department else f"YD-{tenant}-U{employee}"


async def sync_department(db, user, name: str) -> None:
    """业务部门来源为 System，资源检查读取当前引擎引用。"""
    ident = await DepartmentRepository(db).ensure_id(name, description="芋道组织")
    if user.department_id != ident:
        user.department_id = ident
        await db.flush()


async def provision_managed_employee(db, *, tenant: int, employee: int, space: str, department: int | None):
    """在调用方事务内开户或复用芋道员工的空间身份并同步部门引用，提交后返回本地用户。

    返回的用户持久角色恒为 user；工作台角色上限由调用方按本次委托另行套用。
    """
    from yuxi.modules.identity.oidc import OIDCConfig
    from yuxi.modules.identity.repositories.oidc import OIDCRepository

    issuer = f"urn:yudao:tenant:{tenant}"
    subject = f"{employee}:{space}"
    department_ref = department_name(tenant=str(tenant), employee=str(employee), department=department)
    repo = OIDCRepository(db)
    await repo.lock_provider(issuer)
    _, user = await repo.resolve_user(
        OIDCConfig(issuer_url=issuer, default_department=department_ref), {"sub": subject}, {"name": f"员工 {employee}"}
    )
    if user.uid != managed_uid(issuer, subject) or user.role != "user":
        raise PermissionDeniedError("芋道员工身份映射不一致")
    await sync_department(db, user, department_ref)
    await db.commit()
    return user


def managed_uid(issuer: str, subject: str) -> str:
    """托管员工的本地 uid 由发行者与空间主体确定性派生，Java 与引擎各自计算后比对。"""
    return "oidc:" + hashlib.sha256((issuer + "\0" + subject).encode()).hexdigest()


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
    settings = get_studio_bridge_settings()
    if settings is None or not settings.managed_execution or identity.issuer != f"urn:yudao:tenant:{settings.tenant_id}":
        raise PermissionDeniedError("芋道执行授权配置不可用")
    employee, space = identity.subject.split(":", 1)
    if space == "studio" and run is not None and run.source == "scheduled_agent":
        space = "schedules"

    key = (settings.instance_id, settings.tenant_id, employee, space)
    cached = _allowed.get(key)
    if cached is not None and cached[0] > time.monotonic():
        department = cached[1]
    else:
        _allowed.pop(key, None)
        department = await _fetch_decision(settings, employee, space)
        if settings.authz_cache_seconds:
            _allowed[key] = (time.monotonic() + settings.authz_cache_seconds, department)
    await sync_department(db, user, department_name(settings.tenant_id, employee, department))
    return True


async def _fetch_decision(settings: StudioBridgeSettings, employee: str, space: str) -> int:
    """向 Java 回查员工当前权限，网络类失败有限重试，明确拒绝立即返回。"""
    attempts = len(AUTHZ_RETRY_DELAYS) + 1
    for attempt in range(attempts):
        try:
            response = await _post_decision(settings, employee, space)
        except httpx.TransportError as exc:
            failure = exc
        else:
            if response.status_code < 500:
                break
            failure = None
        if attempt < len(AUTHZ_RETRY_DELAYS):
            await asyncio.sleep(AUTHZ_RETRY_DELAYS[attempt])
    else:
        raise AuthorizationUnavailableError("芋道授权服务不可达", code="yudao_authz_unavailable") from failure

    if response.status_code != 200:
        raise AuthorizationUnavailableError("芋道授权服务拒绝了实例签名", code="yudao_authz_unavailable")
    try:
        result = response.json()
    except ValueError as exc:
        raise AuthorizationUnavailableError("芋道授权应答无效", code="yudao_authz_unavailable") from exc
    # Java 经全局异常处理器以 HTTP 200 返回业务码：403 只来自签名、时效、租户或空间校验，属于部署配置问题；
    # 员工停用等由 System 返回其他业务码，与 allowed=false 一样视为撤权。
    if result.get("code") == SIGNATURE_REJECTED:
        raise AuthorizationUnavailableError("芋道拒绝了实例签名，请核对执行授权配置", code="yudao_authz_rejected")
    decision = result.get("data") or {}
    if result.get("code") != 0 or decision.get("allowed") is not True:
        raise PermissionDeniedError("芋道已撤销当前员工的执行权限")
    return decision.get("department") or 0


async def _post_decision(settings: StudioBridgeSettings, employee: str, space: str) -> httpx.Response:
    """每次尝试使用新的一次性签名，Java 侧据此防重放。"""
    nonce = str(uuid4())
    expires = int(time.time()) + 20
    message = "\n".join(("yudao-run-authorization-v1", settings.instance_id, settings.tenant_id, employee, space, nonce, str(expires)))
    signature = hmac.digest(settings.authz_key.encode(), message.encode(), "sha256").hex()
    client = await _shared_client()
    return await client.post(
        settings.authz_url,
        headers={"X-Yudao-Run-Signature": signature, "tenant-id": settings.tenant_id},
        json={"tenant": int(settings.tenant_id), "employee": int(employee), "space": space, "nonce": nonce, "expires": expires},
    )


async def _shared_client() -> httpx.AsyncClient:
    """连接池绑定事件循环；循环变化时（如测试或进程重建）先关闭旧连接池再重建。"""
    global _client, _client_loop
    loop = asyncio.get_running_loop()
    if _client is not None and _client_loop is not loop:
        try:
            await _client.aclose()
        except RuntimeError:
            # 旧循环已关闭时连接池无法再等待，丢弃即可。
            pass
        _client = None
    if _client is None:
        _client = httpx.AsyncClient(timeout=AUTHZ_TIMEOUT_SECONDS, trust_env=False)
        _client_loop = loop
    return _client
