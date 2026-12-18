import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from yuxi.api.dependencies import studio_identity


@pytest.fixture
def bridge(monkeypatch):
    secret = "local-signing-key-for-unit-tests-only-" + uuid4().hex
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", secret)
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_INSTANCE_ID", "plane-a")
    client = AsyncMock()
    client.set.side_effect = [True, False, True, True]
    monkeypatch.setattr(studio_identity, "get_async_redis_client", AsyncMock(return_value=client))
    user = SimpleNamespace(role="user", is_login_locked=lambda: False)
    db = AsyncMock()
    db.scalar.return_value = user
    path = "/api/agent/sample"
    request = Request({"type": "http", "method": "GET", "path": path, "raw_path": path.encode(), "query_string": b""})
    now = int(time.time())
    claims = dict(
        iss="yudao-studio",
        aud="yuxi-studio:plane-a",
        sub="one",
        role="user",
        tenant=21,
        employee=27,
        iat=now,
        exp=now + 30,
        method="GET",
        target=path,
        jti=str(uuid4()),
    )
    return secret, claims, request, db, user


@pytest.mark.asyncio
async def test_request_can_be_used_once_by_the_mapped_role(bridge):
    secret, claims, request, db, user = bridge
    token = jwt.encode(claims, secret, algorithm="HS256")
    assert await studio_identity.resolve_studio_principal(request, token, db) is user
    assert request.state.studio_employee_id == 27
    with pytest.raises(HTTPException) as denied:
        await studio_identity.resolve_studio_principal(request, token, db)
    assert denied.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"tenant": 22},
        {"aud": "yuxi-studio:plane-b"},
        {"method": "PUT"},
        {"target": "/api/agent/other"},
        {"role": "superadmin"},
        {"iss": "other"},
        {"exp": 1},
    ],
)
async def test_wrong_origin_scope_or_role_is_rejected(bridge, change):
    secret, claims, request, db, _ = bridge
    token = jwt.encode({**claims, **change}, secret, algorithm="HS256")
    with pytest.raises(HTTPException) as denied:
        await studio_identity.resolve_studio_principal(request, token, db)
    assert denied.value.status_code == 403


@pytest.mark.asyncio
async def test_metering_uses_its_own_key_when_configured(bridge, monkeypatch):
    secret, claims, request, db, _ = bridge
    metering_key = "metering-key-for-unit-tests-only-" + uuid4().hex
    monkeypatch.setenv("YUXI_STUDIO_METERING_KEY", metering_key)
    meter = {**claims, "employee": 0, "sub": "tenant-meter", "role": "service", "space": "meter"}
    with pytest.raises(HTTPException):
        await studio_identity.verify_studio_assertion(request, jwt.encode(meter, secret, algorithm="HS256"), metering=True)
    accepted = await studio_identity.verify_studio_assertion(
        request, jwt.encode({**meter, "jti": str(uuid4())}, metering_key, algorithm="HS256"), metering=True
    )
    assert accepted["sub"] == "tenant-meter"


@pytest.mark.asyncio
async def test_metering_key_cannot_sign_employee_delegation(bridge, monkeypatch):
    _, claims, request, db, _ = bridge
    metering_key = "metering-key-for-unit-tests-only-" + uuid4().hex
    monkeypatch.setenv("YUXI_STUDIO_METERING_KEY", metering_key)
    with pytest.raises(HTTPException):
        await studio_identity.resolve_studio_principal(request, jwt.encode(claims, metering_key, algorithm="HS256"), db)
