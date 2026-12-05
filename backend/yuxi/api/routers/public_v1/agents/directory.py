"""可见 Agent 的 Public 目录入口。"""

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.api.dependencies.auth import get_db
from yuxi.api.routers.public_v1.agents.auth import PublicAgentContext, require_public_context
from yuxi.modules.agents.models.definitions import Agent
from yuxi.modules.agents.services.directory import get_public_agent, list_public_agents, require_public_agent_knowledge

router = APIRouter(dependencies=[Depends(require_public_context)])


@router.get("/")
async def list_agents(context: PublicAgentContext = Depends(require_public_context), db: AsyncSession = Depends(get_db)):
    """列出凭据所有者可见的主 Agent。"""
    agents = await list_public_agents(user=context.user, db=db)
    return {"data": [_agent_response(agent) for agent in agents]}


@router.get("/{agent_id}")
async def retrieve_agent(
    agent_id: str,
    context: PublicAgentContext = Depends(require_public_context),
    db: AsyncSession = Depends(get_db),
):
    """按后端可见性读取主 Agent。"""
    agent = await get_public_agent(agent_id=agent_id, user=context.user, db=db)
    return _agent_response(agent)


@router.get("/{agent_id}/knowledge/{knowledge_id}", status_code=204, response_class=Response)
async def check_agent_knowledge(
    agent_id: str,
    knowledge_id: str,
    context: PublicAgentContext = Depends(require_public_context),
    db: AsyncSession = Depends(get_db),
):
    """检查当前调用方能否读取该 Agent 显式绑定的知识库。"""
    await require_public_agent_knowledge(agent_id=agent_id, knowledge_id=knowledge_id, user=context.user, db=db)
    return Response(status_code=204)


def _agent_response(agent: Agent) -> dict:
    """只输出公开目录字段。"""
    return {"id": agent.slug, "object": "agent", "name": agent.name, "description": agent.description}
