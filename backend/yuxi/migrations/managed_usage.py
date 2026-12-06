"""芋道托管租户的待投递模型回执，同业务事实一起提交。"""

from sqlalchemy import text

from yuxi.modules.agents.models.runs import AGENT_RUN_TERMINAL_STATUSES


async def install_managed_usage(conn) -> None:
    """在 schema 初始化锁和同一事务下创建回执表，纳入升级前的托管调用。"""
    terminal = ",".join(f"'{status}'" for status in AGENT_RUN_TERMINAL_STATUSES)
    statements = (
        """CREATE TABLE yudao_model_receipts (
            id BIGSERIAL PRIMARY KEY, uid VARCHAR NOT NULL, thread_id VARCHAR NOT NULL,
            run_id VARCHAR NOT NULL, operation_id VARCHAR NOT NULL, usage JSONB,
            revision BIGINT NOT NULL DEFAULT 1, pending BOOLEAN NOT NULL DEFAULT TRUE,
            UNIQUE (run_id,operation_id))""",
        "CREATE INDEX ix_yudao_model_pending ON yudao_model_receipts(id) WHERE pending",
        f"""CREATE VIEW yudao_model_facts AS
            SELECT u.uid, r.thread_id, r.id AS run_id, m.operation_id,
              CASE WHEN m.execution_status='completed' AND r.token_usage::jsonb->>'complete'='true'
                   AND jsonb_typeof(m.usage::jsonb->'input_tokens')='number' AND m.usage->>'input_tokens' ~ '^[0-9]+$'
                   AND jsonb_typeof(m.usage::jsonb->'output_tokens')='number' AND m.usage->>'output_tokens' ~ '^[0-9]+$'
                   AND jsonb_typeof(m.usage::jsonb->'total_tokens')='number' AND m.usage->>'total_tokens' ~ '^[0-9]+$'
                   THEN nullif(m.usage::jsonb,'null'::jsonb) END AS usage
            FROM messages m JOIN agent_runs r ON r.id=m.run_id AND r.session_record_id=m.session_record_id
                  AND r.turn_id=m.turn_id
            JOIN users u ON u.uid=r.uid JOIN oidc_identities i ON i.user_id=u.id
            WHERE i.issuer LIKE 'urn:yudao:tenant:%' AND r.status IN ({terminal}) AND m.role='assistant'
                  AND m.operation_id IS NOT NULL AND (m.message_type='model_audit' OR r.output_message_id=m.id)""",
        """CREATE FUNCTION yudao_record_run(source_run varchar) RETURNS void LANGUAGE sql AS $$
            INSERT INTO yudao_model_receipts(uid,thread_id,run_id,operation_id,usage)
            SELECT uid,thread_id,run_id,operation_id,usage FROM yudao_model_facts WHERE run_id=source_run
            ON CONFLICT (run_id,operation_id) DO UPDATE SET usage=excluded.usage,
               revision=yudao_model_receipts.revision+1,pending=TRUE
            WHERE yudao_model_receipts.usage IS NULL AND excluded.usage IS NOT NULL
            $$""",
        """CREATE FUNCTION yudao_on_run_settled() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN PERFORM yudao_record_run(NEW.id); RETURN NEW; END $$""",
        f"""CREATE TRIGGER yudao_meter_run AFTER INSERT OR UPDATE OF status,token_usage,output_message_id ON agent_runs
            FOR EACH ROW WHEN (NEW.status IN ({terminal}) AND NEW.uid LIKE 'oidc:%') EXECUTE FUNCTION yudao_on_run_settled()""",
        """CREATE FUNCTION yudao_on_message_settled() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN PERFORM yudao_record_run(NEW.run_id); RETURN NEW; END $$""",
        """CREATE TRIGGER yudao_meter_message AFTER INSERT OR UPDATE OF usage,execution_status,message_type ON messages
            FOR EACH ROW WHEN (NEW.role='assistant' AND NEW.run_id IS NOT NULL AND NEW.operation_id IS NOT NULL)
            EXECUTE FUNCTION yudao_on_message_settled()""",
        """INSERT INTO yudao_model_receipts(uid,thread_id,run_id,operation_id,usage)
            SELECT uid,thread_id,run_id,operation_id,usage FROM yudao_model_facts""",
    )
    for sql in statements:
        await conn.execute(text(sql))
