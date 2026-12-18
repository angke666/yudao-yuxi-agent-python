"""芋道托管租户的待投递模型回执：表结构、旧触发器清理与存量回填。

模型事实由应用在 Run 终态、输出绑定与模型审计落库的同一事务内显式写入（repositories/managed_receipts）。
"""

from sqlalchemy import text

from yuxi.modules.agents.models.runs import AGENT_RUN_TERMINAL_STATUSES


def _insert_facts(run_filter: str) -> str:
    terminal = ",".join(f"'{status}'" for status in AGENT_RUN_TERMINAL_STATUSES)
    return f"""
        INSERT INTO yudao_model_receipts(uid,thread_id,run_id,operation_id,usage)
        SELECT u.uid, r.thread_id, r.id, m.operation_id,
          CASE WHEN m.execution_status='completed' AND r.token_usage::jsonb->>'complete'='true'
               AND jsonb_typeof(m.usage::jsonb->'input_tokens')='number' AND m.usage->>'input_tokens' ~ '^[0-9]+$'
               AND jsonb_typeof(m.usage::jsonb->'output_tokens')='number' AND m.usage->>'output_tokens' ~ '^[0-9]+$'
               AND jsonb_typeof(m.usage::jsonb->'total_tokens')='number' AND m.usage->>'total_tokens' ~ '^[0-9]+$'
               THEN nullif(m.usage::jsonb,'null'::jsonb) END
        FROM messages m JOIN agent_runs r ON r.id=m.run_id AND r.session_record_id=m.session_record_id
              AND r.turn_id=m.turn_id
        JOIN users u ON u.uid=r.uid JOIN oidc_identities i ON i.user_id=u.id
        WHERE i.issuer LIKE 'urn:yudao:tenant:%' AND r.status IN ({terminal}) {run_filter}
              AND m.role='assistant' AND m.operation_id IS NOT NULL
              AND (m.message_type='model_audit' OR r.output_message_id=m.id)
        ON CONFLICT (run_id,operation_id) DO NOTHING
    """


async def upgrade_managed_usage_v2(conn) -> None:
    """补齐用途列，移除旧数据库触发器/视图/函数，并把存量托管事实纳入回执。"""
    statements = (
        "ALTER TABLE yudao_model_receipts ADD COLUMN IF NOT EXISTS purpose VARCHAR",
        "ALTER TABLE yudao_model_receipts ALTER COLUMN run_id DROP NOT NULL",
        """CREATE UNIQUE INDEX IF NOT EXISTS ux_yudao_model_auxiliary
            ON yudao_model_receipts(operation_id) WHERE run_id IS NULL""",
        "DROP TRIGGER IF EXISTS yudao_meter_run ON agent_runs",
        "DROP TRIGGER IF EXISTS yudao_meter_message ON messages",
        "DROP FUNCTION IF EXISTS yudao_on_run_settled()",
        "DROP FUNCTION IF EXISTS yudao_on_message_settled()",
        "DROP FUNCTION IF EXISTS yudao_record_run(varchar)",
        "DROP VIEW IF EXISTS yudao_model_facts",
    )
    for sql in statements:
        await conn.execute(text(sql))
    await conn.execute(text(_insert_facts("")))


async def upgrade_managed_usage_v3(conn) -> None:
    """记录回执主体类型与 APP 终端用户标识；旧回执只可能来自托管员工，按默认值归类。"""
    for sql in (
        "ALTER TABLE yudao_model_receipts ADD COLUMN IF NOT EXISTS subject_kind VARCHAR NOT NULL DEFAULT 'managed'",
        "ALTER TABLE yudao_model_receipts ADD COLUMN IF NOT EXISTS end_user_id VARCHAR",
    ):
        await conn.execute(text(sql))


async def install_managed_usage(conn) -> None:
    """在 schema 初始化锁和同一事务下创建回执表；旧格式表保持原样以便升级。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS yudao_model_receipts (
            id BIGSERIAL PRIMARY KEY, uid VARCHAR NOT NULL, thread_id VARCHAR NOT NULL,
            run_id VARCHAR NOT NULL, operation_id VARCHAR NOT NULL, usage JSONB,
            revision BIGINT NOT NULL DEFAULT 1, pending BOOLEAN NOT NULL DEFAULT TRUE,
            UNIQUE (run_id,operation_id))""",
        "CREATE INDEX IF NOT EXISTS ix_yudao_model_pending ON yudao_model_receipts(id) WHERE pending",
    ):
        await conn.execute(text(sql))
