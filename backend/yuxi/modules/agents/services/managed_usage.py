"""托管租户模型操作的计量和幂等投递。"""

import json
from uuid import uuid4

from sqlalchemy import text

from yuxi.infrastructure.postgres.manager import pg_manager
from yuxi.modules.agents.models.runs import AgentRun
from yuxi.modules.identity.repositories.users import UserRepository
from yuxi.modules.identity.services.yudao_execution import require_managed_execution
from yuxi.modules.models.providers.builtin import USAGE_UNTRUSTED_PROVIDER_IDS


async def tenant_usage_page(db, tenant: str) -> dict:
    """只读取当前实例租户尚未确认的事实版本。"""
    result = await db.execute(
        text("""
        SELECT p.id,p.revision,i.subject,p.thread_id,p.run_id,p.operation_id,p.usage,COALESCE(r.agent_slug,s.agent_id) AS agent
        FROM yudao_model_receipts p JOIN users u ON u.uid=p.uid
        JOIN oidc_identities i ON i.user_id=u.id
        LEFT JOIN agent_runs r ON r.id=p.run_id AND r.uid=p.uid
        LEFT JOIN sessions s ON s.thread_id=p.thread_id AND s.uid=p.uid
        WHERE p.pending AND i.issuer=:issuer ORDER BY p.id LIMIT 100
    """),
        {"issuer": f"urn:yudao:tenant:{tenant}"},
    )
    entries = []
    for row in result:
        employee, space = row.subject.split(":", 1)
        if not employee.isdecimal() or space not in {"studio", "creation", "assistant"}:
            raise ValueError("无效的芋道托管主体")
        entries.append(
            {
                "id": row.id,
                "revision": row.revision,
                "employee": int(employee),
                "space": space,
                "session": row.thread_id,
                "agent": row.agent,
                "run_id": row.run_id,
                "operation_id": row.operation_id,
                "usage": validated_tokens(row.usage),
            }
        )
    return {"data": entries}


def validated_tokens(value):
    """完整非负数字可参与计量，缺失任一项归入待核对。"""
    fields = ("input_tokens", "output_tokens", "total_tokens")
    if not isinstance(value, dict) or any(type(value.get(k)) is not int or value[k] < 0 for k in fields):
        return None
    return {k: value[k] for k in fields}


async def acknowledge_usage(db, tenant: str, pairs) -> None:
    """跨进程重投安全；确认旧版本不会吞掉新补充的用量。"""
    await db.execute(
        text("""
        UPDATE yudao_model_receipts p SET pending=FALSE FROM users u
        JOIN oidc_identities i ON i.user_id=u.id
        WHERE p.uid=u.uid AND i.issuer=:issuer AND p.id=:id AND p.revision=:revision AND p.pending
    """),
        [{"issuer": f"urn:yudao:tenant:{tenant}", "id": ident, "revision": revision} for ident, revision in pairs],
    )
    await db.commit()


async def auxiliary_model_call(model, prompt, *, uid, thread_id, purpose, run_id=None, **kwargs):
    """标题、压缩和标注的直接模型请求在授权后持久登记，进程中断保留待核对事实。"""
    if not str(uid).startswith("oidc:"):
        return await model.ainvoke(prompt, **kwargs)
    operation = str(uuid4())
    async with pg_manager.get_async_session_context() as db:
        user = await UserRepository(db).get_by_uid_with_db(db, uid)
        run = await db.get(AgentRun, run_id) if run_id else None
        if run_id and (run is None or run.uid != uid or run.thread_id != thread_id):
            raise ValueError("辅助模型调用与已持久执行归属不一致")
        managed = await require_managed_execution(db, user, run)
        if managed:
            await db.execute(
                text("""
                INSERT INTO yudao_model_receipts(uid,thread_id,run_id,operation_id)
                VALUES (:uid,:thread,:run,:purpose)
            """),
                {"uid": uid, "thread": thread_id, "run": operation, "purpose": purpose},
            )
    outcome = await model.ainvoke(prompt, **kwargs)
    provider = (getattr(model, "metadata", {}) or {}).get("yuxi_provider_id")
    usage = validated_tokens(getattr(outcome, "usage_metadata", None))
    if managed and provider and provider not in USAGE_UNTRUSTED_PROVIDER_IDS and usage is not None:
        async with pg_manager.get_async_session_context() as db:
            await db.execute(
                text("""
                UPDATE yudao_model_receipts SET usage=CAST(:usage AS jsonb),revision=revision+1,pending=TRUE
                WHERE run_id=:run AND operation_id=:purpose
            """),
                {"usage": json.dumps(usage), "run": operation, "purpose": purpose},
            )
    return outcome
