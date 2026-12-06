"""芋道专属数据面的用量对账接口。"""

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.api.dependencies.auth import get_db
from yuxi.api.dependencies.studio_identity import verify_studio_assertion
from yuxi.modules.agents.services.managed_usage import acknowledge_usage, tenant_usage_page

router = APIRouter()


@router.get("/internal/yudao/usage")
async def read_usage(
    request: Request,
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
):
    """只有绑定本实例和本次请求的计量服务可以取用量。"""
    if not authorization.startswith("YudaoMeter "):
        raise HTTPException(403, "需要租户计量委托")
    claims = await verify_studio_assertion(request, authorization.removeprefix("YudaoMeter "), metering=True)
    return await tenant_usage_page(db, str(claims["tenant"]))


@router.post("/internal/yudao/usage/ack")
async def ack_usage(
    request: Request,
    receipts: str = Query(min_length=3, max_length=3200),
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
):
    """仅确认本租户已入账的回执版本；重复确认无副作用。"""
    if not authorization.startswith("YudaoMeter "):
        raise HTTPException(403, "需要租户计量委托")
    claims = await verify_studio_assertion(request, authorization.removeprefix("YudaoMeter "), metering=True)
    try:
        pairs = [tuple(map(int, part.split("."))) for part in receipts.split(",")]
        if len(pairs) > 100 or any(len(pair) != 2 or min(pair) < 1 or max(pair) >= 2**63 for pair in pairs):
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "回执格式无效") from exc
    await acknowledge_usage(db, str(claims["tenant"]), pairs)
    return {"accepted": True}
