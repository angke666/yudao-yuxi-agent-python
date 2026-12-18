"""v0.2.0 业务库升到合并上游后的当前结构。

旧库已经记录 business=3，但缺少上游 v0.8.1 的插件、工作区和命令结构，
同时保留着 Skill 依赖列与旧配置中的入口 Skill 选择。这里在一个事务内补齐
结构、迁移 Skill 文件与配置，并把芋道回执表升到当前 yudao 域版本。
"""

from __future__ import annotations

import json
import os
from pathlib import PurePosixPath

import yaml
from sqlalchemy import text

from yuxi.infrastructure.filesystem import open_regular_file_fd
from yuxi.infrastructure.runtime_settings import get_skill_data_dir
from yuxi.migrations.business_v3 import _upgrade_schedules, remove_session_paths
from yuxi.migrations.managed_usage import install_managed_usage, upgrade_managed_usage_v2, upgrade_managed_usage_v3
from yuxi.modules.agents.models.session_commands import SessionCommand
from yuxi.modules.extensions.skills.package import compute_skill_directory_hash, load_skill_frontmatter, split_skill_frontmatter
from yuxi.modules.sandbox.models import SandboxExecution
from yuxi.modules.workspace.models import WorkspaceRecentFiles, WorkspaceUsage

DEPENDENCY_FIELDS = ("tool_dependencies", "mcp_dependencies", "skill_dependencies")


async def upgrade_legacy_fork(conn) -> None:
    """补齐上游结构与插件数据，并把旧 Skill 依赖配置转换为显式插件选择。"""
    if not await _table_exists(conn, "workspace_recent_files"):
        await conn.execute(text("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS agent_state_view JSONB"))
        if await _column_exists(conn, "sessions", "cooperation_name"):
            await remove_session_paths(conn)
        await _create_table(conn, WorkspaceRecentFiles)
        await _create_table(conn, WorkspaceUsage)

        if await _table_exists(conn, "sandbox_commands"):
            await conn.execute(text("DROP TABLE sandbox_commands"))
        if not await _column_exists(conn, "user_sandboxes", "pause_check_required"):
            await conn.execute(text("ALTER TABLE user_sandboxes ADD COLUMN pause_check_required BOOLEAN NOT NULL DEFAULT FALSE"))
        await _create_table(conn, SandboxExecution)
        await _create_table(conn, SessionCommand)

        if not await _column_exists(conn, "scheduled_agent_jobs", "target"):
            await _upgrade_schedules(conn)

        if not await _column_exists(conn, "mcp_servers", "code_owned"):
            await conn.execute(text("ALTER TABLE mcp_servers ADD COLUMN code_owned BOOLEAN NOT NULL DEFAULT FALSE"))
            await conn.execute(text("COMMENT ON COLUMN mcp_servers.code_owned IS '由代码发布的内置连接'"))
            from yuxi.modules.extensions.mcp.builtin import BUILTIN_MCP_SERVERS

            await conn.execute(
                text("UPDATE mcp_servers SET code_owned=TRUE WHERE created_by='system' AND (auth_mode='delegation' OR slug = ANY(:slugs))"),
                {"slugs": list(BUILTIN_MCP_SERVERS)},
            )

        if await _column_exists(conn, "skills", "tool_dependencies"):
            await _migrate_skill_dependencies(conn)

    await install_managed_usage(conn)
    await upgrade_managed_usage_v2(conn)
    await upgrade_managed_usage_v3(conn)


async def _migrate_skill_dependencies(conn) -> None:
    """把旧 Skill 依赖列和配置入口转换成插件选择，并去掉旧依赖字段。"""
    from yuxi.modules.extensions.plugins.registry import get_plugins

    plugins = get_plugins()
    entry_to_plugin = {plugin.entry_skill: plugin.plugin_id for plugin in plugins}
    mcp_to_plugin = {slug: plugin.plugin_id for plugin in plugins for slug in plugin.mcp_slugs()}

    rows = (
        (
            await conn.execute(
                text("SELECT id, slug, dir_path, tool_dependencies, mcp_dependencies, skill_dependencies FROM skills ORDER BY id")
            )
        )
        .mappings()
        .all()
    )
    knowledge_skills: set[str] = set()
    for row in rows:
        dependencies = row["mcp_dependencies"] or []
        if isinstance(dependencies, str):
            try:
                dependencies = json.loads(dependencies)
            except ValueError:
                dependencies = []
        if "knowledge" in dependencies:
            knowledge_skills.add(row["slug"])
        await _strip_skill_file_dependencies(conn, row)

    await _convert_configs(conn, entry_to_plugin, mcp_to_plugin, knowledge_skills)
    for field in DEPENDENCY_FIELDS:
        await conn.execute(text(f"ALTER TABLE skills DROP COLUMN IF EXISTS {field}"))


async def _strip_skill_file_dependencies(conn, row) -> None:
    """去掉文件 frontmatter 的旧依赖字段并刷新内容摘要，正文保持原样。"""
    relative = PurePosixPath(str(row["dir_path"]))
    if relative.is_absolute() or ".." in relative.parts:
        return
    root = get_skill_data_dir()
    skill_dir = root.joinpath(*relative.parts)
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return
    with open_regular_file_fd(skill_md.anchor, skill_md.parts[1:]) as (fd, _):
        with os.fdopen(os.dup(fd), encoding="utf-8") as stream:
            content = stream.read()
    frontmatter, body = split_skill_frontmatter(content)
    metadata = load_skill_frontmatter(frontmatter.replace("\r\n", "\n").replace("\r", "\n"))
    if not any(key in metadata for key in DEPENDENCY_FIELDS):
        return
    for key in DEPENDENCY_FIELDS:
        metadata.pop(key, None)
    header = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False)
    skill_md.write_bytes(f"---\n{header}---\n{body}".encode())
    digest = compute_skill_directory_hash(skill_dir).hex()
    await conn.execute(
        text("UPDATE skills SET content_hash=:hash WHERE id=:id"),
        {"hash": digest, "id": row["id"]},
    )


async def _convert_configs(conn, entry_to_plugin, mcp_to_plugin, knowledge_skills: set[str]) -> None:
    """旧配置里的入口 Skill 与专属连接改成显式插件，保留其余资源选择。"""
    for table, column, wrapped in (("agents", "config_json", True), ("sessions", "config_snapshot", False)):
        rows = (await conn.execute(text(f"SELECT id, {column} AS config FROM {table} ORDER BY id"))).mappings().all()
        for row in rows:
            original = row["config"]
            if not isinstance(original, dict):
                continue
            context = original.get("context") if wrapped else original
            if not isinstance(context, dict):
                continue
            converted = _convert_context(context, entry_to_plugin, mcp_to_plugin, knowledge_skills)
            if converted == context:
                continue
            after = {**original, "context": converted} if wrapped else converted
            await conn.execute(
                text(f"UPDATE {table} SET {column}=CAST(:config AS JSON) WHERE id=:id"),
                {"config": json.dumps(after, ensure_ascii=False), "id": row["id"]},
            )


def _convert_context(context: dict, entry_to_plugin, mcp_to_plugin, knowledge_skills: set[str]) -> dict:
    converted = dict(context)
    plugins = list(converted.get("plugins") or [])

    def add_plugin(plugin_id: str) -> None:
        if plugin_id not in plugins:
            plugins.append(plugin_id)

    selected_skills: list[str] = []
    for field in ("skills", "preload_skills"):
        value = converted.get(field)
        if value == "all":
            if field == "skills" and entry_to_plugin.get("knowledge-base"):
                add_plugin("knowledge-base")
            selected_skills.extend(knowledge_skills)
            continue
        if not isinstance(value, list):
            continue
        kept = []
        for slug in value:
            if not isinstance(slug, str):
                kept.append(slug)
                continue
            selected_skills.append(slug)
            plugin_id = entry_to_plugin.get(slug)
            if plugin_id:
                add_plugin(plugin_id)
            else:
                kept.append(slug)
        converted[field] = kept

    mcps = converted.get("mcps")
    if mcps == "all":
        if entry_to_plugin.get("knowledge-base"):
            add_plugin("knowledge-base")
    elif isinstance(mcps, list):
        kept_mcps = []
        for slug in mcps:
            plugin_id = mcp_to_plugin.get(slug) if isinstance(slug, str) else None
            if plugin_id:
                add_plugin(plugin_id)
            else:
                kept_mcps.append(slug)
        converted["mcps"] = kept_mcps

    if any(slug in knowledge_skills for slug in selected_skills):
        add_plugin("knowledge-base")

    if plugins or "plugins" in converted:
        converted["plugins"] = plugins
    return converted


async def _table_exists(conn, name: str) -> bool:
    return bool(await conn.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name}))


async def _column_exists(conn, table: str, column: str) -> bool:
    return bool(
        await conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND table_name=:table AND column_name=:column)"
            ),
            {"table": table, "column": column},
        )
    )


async def _create_table(conn, model) -> None:
    await conn.run_sync(lambda sync_conn: model.__table__.create(sync_conn, checkfirst=True))
