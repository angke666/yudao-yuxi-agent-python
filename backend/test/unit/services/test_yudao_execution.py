from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from yuxi.modules.identity.services import yudao_execution
from yuxi.shared.errors import PermissionDeniedError

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]

URL = "https://java.internal/rpc/authz"


class Java:
    """按脚本依次返回应答或抛出传输异常的 Java 授权端点替身。"""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def allowed(department=7):
    return httpx.Response(200, json={"code": 0, "data": {"allowed": True, "department": department}})


def denied():
    return httpx.Response(200, json={"code": 0, "data": {"allowed": False}})


@pytest.fixture
def plane(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", "s" * 32)
    monkeypatch.setenv("YUXI_INSTANCE_ID", "plane-a")
    monkeypatch.setenv("YUXI_YUDAO_AUTHZ_URL", URL)
    monkeypatch.setenv("YUXI_YUDAO_AUTHZ_KEY", "a" * 32)
    monkeypatch.setattr(yudao_execution, "AUTHZ_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(yudao_execution, "_allowed", {})
    monkeypatch.setattr(yudao_execution, "sync_department", AsyncMock())

    def install(java: Java):
        client = httpx.AsyncClient(transport=httpx.MockTransport(java))

        async def shared():
            return client

        monkeypatch.setattr(yudao_execution, "_shared_client", shared)
        return java

    return install


def actor(employee="27", space="studio"):
    identity = SimpleNamespace(issuer="urn:yudao:tenant:21", subject=f"{employee}:{space}")
    db = AsyncMock()
    db.scalar.return_value = identity
    user = SimpleNamespace(id=1, is_deleted=0, is_login_locked=lambda: False)
    return db, user


async def test_allowed_decision_is_cached_per_employee_and_space(plane):
    java = plane(Java(allowed()))
    db, user = actor()
    for _ in range(10):
        assert await yudao_execution.require_managed_execution(db, user, None) is True
    assert len(java.calls) == 1

    scheduled = SimpleNamespace(source="scheduled_agent")
    await yudao_execution.require_managed_execution(db, user, scheduled)
    assert len(java.calls) == 2, "schedules 空间必须单独回查"


async def test_cache_disabled_sees_revocation_immediately(plane, monkeypatch):
    monkeypatch.setenv("YUXI_YUDAO_AUTHZ_CACHE_SECONDS", "0")
    java = plane(Java(allowed(), denied()))
    db, user = actor()
    await yudao_execution.require_managed_execution(db, user, None)
    with pytest.raises(PermissionDeniedError) as revoked:
        await yudao_execution.require_managed_execution(db, user, None)
    assert not isinstance(revoked.value, yudao_execution.AuthorizationUnavailableError)
    assert len(java.calls) == 2


async def test_denial_is_not_cached(plane):
    java = plane(Java(denied(), allowed()))
    db, user = actor()
    with pytest.raises(PermissionDeniedError):
        await yudao_execution.require_managed_execution(db, user, None)
    assert await yudao_execution.require_managed_execution(db, user, None) is True
    assert len(java.calls) == 2


async def test_transient_failures_are_retried(plane):
    java = plane(Java(httpx.Response(503), httpx.ConnectError("reset"), allowed()))
    db, user = actor()
    assert await yudao_execution.require_managed_execution(db, user, None) is True
    assert len(java.calls) == 3
    signatures = {call.headers["X-Yudao-Run-Signature"] for call in java.calls}
    assert len(signatures) == 3, "每次重试必须使用新的一次性签名"


async def test_unreachable_java_is_distinct_from_revocation(plane):
    java = plane(Java(httpx.ConnectTimeout("slow")))
    db, user = actor()
    with pytest.raises(yudao_execution.AuthorizationUnavailableError) as failure:
        await yudao_execution.require_managed_execution(db, user, None)
    assert failure.value.code == "yudao_authz_unavailable"
    assert len(java.calls) == 3


async def test_signature_rejection_is_not_reported_as_revocation(plane):
    # Java 的实际返回：HTTP 200，业务码 403。
    java = plane(Java(httpx.Response(200, json={"code": 403, "msg": "无效的执行授权委托", "data": None})))
    db, user = actor()
    with pytest.raises(yudao_execution.AuthorizationUnavailableError) as failure:
        await yudao_execution.require_managed_execution(db, user, None)
    assert failure.value.code == "yudao_authz_rejected"
    assert len(java.calls) == 1


async def test_disabled_employee_business_error_is_revocation(plane):
    plane(Java(httpx.Response(200, json={"code": 1002003004, "msg": "用户已被禁用", "data": None})))
    db, user = actor()
    with pytest.raises(PermissionDeniedError) as revoked:
        await yudao_execution.require_managed_execution(db, user, None)
    assert not isinstance(revoked.value, yudao_execution.AuthorizationUnavailableError)


async def test_gateway_level_http_rejection_is_not_retried(plane):
    java = plane(Java(httpx.Response(401)))
    db, user = actor()
    with pytest.raises(yudao_execution.AuthorizationUnavailableError):
        await yudao_execution.require_managed_execution(db, user, None)
    assert len(java.calls) == 1


async def test_other_tenant_identity_is_refused_without_calling_java(plane):
    java = plane(Java(allowed()))
    db, user = actor()
    db.scalar.return_value = SimpleNamespace(issuer="urn:yudao:tenant:22", subject="27:studio")
    with pytest.raises(PermissionDeniedError):
        await yudao_execution.require_managed_execution(db, user, None)
    assert java.calls == []


async def test_native_oidc_user_with_same_uid_prefix_is_not_managed(plane):
    # uid 前缀只是预筛；是否托管由 issuer=urn:yudao:tenant:* 的身份映射决定。
    java = plane(Java(allowed()))
    db = AsyncMock()
    db.scalar.return_value = None
    user = SimpleNamespace(id=1, uid="oidc:native", is_deleted=0, is_login_locked=lambda: False)
    assert await yudao_execution.require_managed_execution(db, user, None) is False
    assert java.calls == []


async def test_connection_pool_is_closed_when_event_loop_changes(monkeypatch):
    stale = httpx.AsyncClient()
    monkeypatch.setattr(yudao_execution, "_client", stale)
    monkeypatch.setattr(yudao_execution, "_client_loop", object())
    fresh = await yudao_execution._shared_client()
    try:
        assert fresh is not stale and stale.is_closed
        assert await yudao_execution._shared_client() is fresh
    finally:
        await fresh.aclose()
        monkeypatch.setattr(yudao_execution, "_client", None)
        monkeypatch.setattr(yudao_execution, "_client_loop", None)
