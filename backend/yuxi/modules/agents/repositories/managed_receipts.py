"""芋道托管租户与已绑定 APP 终端用户的待投递模型回执：在 Run 终态与模型用量落库的同一事务内显式写入。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.infrastructure.runtime_settings import get_studio_bridge_settings
from yuxi.modules.agents.models.runs import AGENT_RUN_TERMINAL_STATUSES

_TERMINAL = ",".join(f"'{status}'" for status in AGENT_RUN_TERMINAL_STATUSES)

_MANAGED_IDENTITY = """
EXISTS (
  SELECT 1 FROM oidc_identities i
  WHERE i.user_id=u.id AND i.issuer LIKE 'urn:yudao:tenant:%'
)
"""

_INSERT_FACTS = f"""
INSERT INTO yudao_model_receipts(uid,thread_id,run_id,operation_id,subject_kind,end_user_id,usage)
SELECT u.uid, r.thread_id, r.id, m.operation_id,
  CASE WHEN {_MANAGED_IDENTITY} THEN 'managed' ELSE 'app_end_user' END,
  CASE WHEN u.user_kind='end_user' THEN u.end_user_id END,
  CASE WHEN m.execution_status='completed' AND r.token_usage::jsonb->>'complete'='true'
       AND jsonb_typeof(m.usage::jsonb->'input_tokens')='number' AND m.usage->>'input_tokens' ~ '^[0-9]+$'
       AND jsonb_typeof(m.usage::jsonb->'output_tokens')='number' AND m.usage->>'output_tokens' ~ '^[0-9]+$'
       AND jsonb_typeof(m.usage::jsonb->'total_tokens')='number' AND m.usage->>'total_tokens' ~ '^[0-9]+$'
       THEN nullif(m.usage::jsonb,'null'::jsonb) END
FROM messages m
JOIN agent_runs r ON r.id=m.run_id AND r.session_record_id=m.session_record_id AND r.turn_id=m.turn_id
JOIN users u ON u.uid=r.uid
WHERE r.status IN ({_TERMINAL}) AND r.id=:run_id
  AND ({_MANAGED_IDENTITY} {{app_condition}})
  AND m.role='assistant' AND m.operation_id IS NOT NULL
  AND (m.message_type='model_audit' OR r.output_message_id=m.id)
ON CONFLICT (run_id,operation_id) DO UPDATE SET usage=excluded.usage,
  revision=yudao_model_receipts.revision+1, pending=TRUE
WHERE yudao_model_receipts.usage IS NULL AND excluded.usage IS NOT NULL
"""


def _insert_statement(apps: list[str]):
    if not apps:
        return text(_INSERT_FACTS.format(app_condition="")), {}
    names = []
    params = {}
    for index, app in enumerate(apps):
        key = f"app_{index}"
        names.append(f":{key}")
        params[key] = app
    condition = f"OR (u.user_kind='end_user' AND u.app_id IN ({','.join(names)}))"
    return text(_INSERT_FACTS.format(app_condition=condition)), params


async def record_managed_receipts(db: AsyncSession, run_id: str) -> None:
    """把该 Run 当前的托管员工或已绑定 APP 终端用户的模型事实写成待投递回执，与调用方在同一事务内提交。

    在 Run 终态变更、输出消息绑定、模型审计完成或写法变更处显式调用，取代旧数据库触发器。
    APP 终端用户只有在 APP 绑定到本实例租户（YUXI_YUDAO_APP_TENANTS）时才生成回执。
    非 PostgreSQL（单元测试的 sqlite）或未安装回执表的隔离测试库直接跳过。
    """
    get_bind = getattr(db, "get_bind", None)
    if get_bind is None or getattr(getattr(get_bind(), "dialect", None), "name", "") != "postgresql":
        return
    info = getattr(db, "info", None)
    if not isinstance(info, dict):
        return
    ready = info.get("yudao_receipts_ready")
    if ready is None:
        ready = bool(await db.scalar(text("SELECT to_regclass('yudao_model_receipts') IS NOT NULL")))
        info["yudao_receipts_ready"] = ready
    if not ready:
        return
    settings = get_studio_bridge_settings()
    apps = list(settings.app_ids) if settings else []
    statement, extra = _insert_statement(apps)
    await db.execute(statement, {"run_id": run_id, **extra})
