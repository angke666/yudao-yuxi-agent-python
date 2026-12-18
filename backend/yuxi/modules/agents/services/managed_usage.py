"""托管租户与已绑定 APP 终端用户的模型操作计量和幂等投递。"""

import json
import re
from uuid import uuid4

from sqlalchemy import text

from yuxi.infrastructure.postgres.manager import pg_manager
from yuxi.infrastructure.runtime_settings import get_studio_bridge_settings
from yuxi.modules.agents.models.runs import AgentRun
from yuxi.modules.identity.repositories.users import UserRepository
from yuxi.modules.identity.services.yudao_execution import require_managed_execution
from yuxi.modules.models.providers.builtin import USAGE_UNTRUSTED_PROVIDER_IDS

MANAGED_SPACES = {"studio", "creation", "assistant"}
END_USER_PATTERN = re.compile(r"tenant-(\d+)-employee-(\d+)")

_PAGE_SQL = """
        SELECT p.id,p.revision,p.subject_kind,p.end_user_id,
               (SELECT i.subject FROM oidc_identities i
                 WHERE i.user_id=u.id AND i.issuer=:issuer LIMIT 1) AS subject,
               u.app_id AS app_id,
               p.thread_id,COALESCE(p.run_id,'aux-'||p.operation_id) AS run_id,
               p.operation_id,p.purpose,p.usage,COALESCE(r.agent_slug,s.agent_id) AS agent
        FROM yudao_model_receipts p JOIN users u ON u.uid=p.uid
        LEFT JOIN agent_runs r ON r.id=p.run_id AND r.uid=p.uid
        LEFT JOIN sessions s ON s.thread_id=p.thread_id AND s.uid=p.uid
        WHERE p.pending AND (
          (p.subject_kind='managed' AND EXISTS (
            SELECT 1 FROM oidc_identities i WHERE i.user_id=u.id AND i.issuer=:issuer
          ))
          {app_clause}
        )
        ORDER BY p.id LIMIT 100
    """

_ACK_SQL = """
        UPDATE yudao_model_receipts p SET pending=FALSE
        WHERE p.id=:id AND p.revision=:revision AND p.pending AND (
          (p.subject_kind='managed' AND EXISTS (
            SELECT 1 FROM users u JOIN oidc_identities i ON i.user_id=u.id
            WHERE u.uid=p.uid AND i.issuer=:issuer
          ))
          {app_clause}
        )
    """


def _app_list(apps: list[str]) -> tuple[str, dict[str, str]]:
    """按绑定 APP 展开 IN 参数，避免空列表数组推断失败。"""
    if not apps:
        return "", {}
    names = []
    params = {}
    for index, app in enumerate(apps):
        key = f"app_{index}"
        names.append(f":{key}")
        params[key] = app
    return f"({','.join(names)})", params


def _bound_apps(tenant: str) -> list[str]:
    settings = get_studio_bridge_settings()
    return list(settings.app_ids) if settings and settings.tenant_id == tenant else []


def _managed_subject(subject: str | None):
    employee, _, space = (subject or "").partition(":")
    if employee.isdecimal() and space in MANAGED_SPACES:
        return int(employee), space, None
    return None, None, "无效的芋道托管主体"


def _app_subject(end_user_id: str | None, tenant: str, app_id: str | None):
    match = END_USER_PATTERN.fullmatch(end_user_id or "")
    if match is None or match.group(1) != tenant or int(match.group(2)) <= 0 or not app_id:
        return None, None, "无效的芋道 APP 终端用户主体"
    return int(match.group(2)), app_id, None


async def tenant_usage_page(db, tenant: str) -> dict:
    """只读取当前实例租户尚未确认的事实版本。"""
    app_list, app_params = _app_list(_bound_apps(tenant))
    clause = f"OR (p.subject_kind='app_end_user' AND u.user_kind='end_user' AND u.app_id IN {app_list})" if app_list else ""
    result = await db.execute(
        text(_PAGE_SQL.format(app_clause=clause)),
        {"issuer": f"urn:yudao:tenant:{tenant}", **app_params},
    )
    entries = []
    for row in result:
        # 单条主体异常不能阻塞其余回执投递；原样标注，由 Java 隔离后确认。
        if row.subject_kind == "app_end_user":
            employee, space, reason = _app_subject(row.end_user_id, tenant, row.app_id)
        else:
            employee, space, reason = _managed_subject(row.subject)
        entry = {
            "id": row.id,
            "revision": row.revision,
            "subject_kind": row.subject_kind,
            "employee": employee,
            "space": space,
            "session": row.thread_id,
            "agent": row.agent,
            "run_id": row.run_id,
            "operation_id": row.operation_id,
            "purpose": row.purpose,
            "usage": validated_tokens(row.usage),
        }
        if reason is not None:
            entry["invalid"] = reason
        entries.append(entry)
    return {"data": entries}


def validated_tokens(value):
    """完整非负数字可参与计量，缺失任一项归入待核对。"""
    fields = ("input_tokens", "output_tokens", "total_tokens")
    if not isinstance(value, dict) or any(type(value.get(k)) is not int or value[k] < 0 for k in fields):
        return None
    return {k: value[k] for k in fields}


async def acknowledge_usage(db, tenant: str, pairs) -> None:
    """跨进程重投安全；确认旧版本不会吞掉新补充的用量。"""
    app_list, app_params = _app_list(_bound_apps(tenant))
    clause = (
        "OR (p.subject_kind='app_end_user' AND EXISTS (SELECT 1 FROM users u "
        f"WHERE u.uid=p.uid AND u.user_kind='end_user' AND u.app_id IN {app_list}))"
        if app_list
        else ""
    )
    issuer = f"urn:yudao:tenant:{tenant}"
    await db.execute(
        text(_ACK_SQL.format(app_clause=clause)),
        [{"issuer": issuer, "id": ident, "revision": revision, **app_params} for ident, revision in pairs],
    )
    await db.commit()


async def auxiliary_model_call(model, prompt, *, uid, thread_id, purpose, run_id=None, **kwargs):
    """标题、压缩和标注的直接模型请求在授权后持久登记，进程中断保留待核对事实。"""
    if not str(uid).startswith("oidc:"):
        settings = get_studio_bridge_settings()
        if settings is None or not settings.app_ids:
            return await model.ainvoke(prompt, **kwargs)
    operation = str(uuid4())
    subject_kind = None
    end_user_id = None
    async with pg_manager.get_async_session_context() as db:
        user = await UserRepository(db).get_by_uid_with_db(db, uid)
        run = await db.get(AgentRun, run_id) if run_id else None
        if run_id and (run is None or run.uid != uid or run.thread_id != thread_id):
            raise ValueError("辅助模型调用与已持久执行归属不一致")
        managed = await require_managed_execution(db, user, run)
        if managed:
            subject_kind = "managed"
        elif user is not None and user.user_kind == "end_user":
            settings = get_studio_bridge_settings()
            if settings is not None and user.app_id in settings.app_ids:
                subject_kind, end_user_id = "app_end_user", user.end_user_id
        if subject_kind is not None:
            # run_id 为空时输出 aux-<操作号>；旧格式行保留原值，Java 账本主键因此保持稳定。
            await db.execute(
                text("""
                INSERT INTO yudao_model_receipts(uid,thread_id,run_id,operation_id,purpose,subject_kind,end_user_id)
                VALUES (:uid,:thread,:run,:operation,:purpose,:subject_kind,:end_user_id)
            """),
                {
                    "uid": uid,
                    "thread": thread_id,
                    "run": run_id,
                    "operation": operation,
                    "purpose": purpose,
                    "subject_kind": subject_kind,
                    "end_user_id": end_user_id,
                },
            )
    outcome = await model.ainvoke(prompt, **kwargs)
    provider = (getattr(model, "metadata", {}) or {}).get("yuxi_provider_id")
    usage = validated_tokens(getattr(outcome, "usage_metadata", None))
    if subject_kind is not None and provider and provider not in USAGE_UNTRUSTED_PROVIDER_IDS and usage is not None:
        async with pg_manager.get_async_session_context() as db:
            await db.execute(
                text("""
                UPDATE yudao_model_receipts SET usage=CAST(:usage AS jsonb),revision=revision+1,pending=TRUE
                WHERE operation_id=:operation AND purpose=:purpose
            """),
                {"usage": json.dumps(usage), "operation": operation, "purpose": purpose},
            )
    return outcome
