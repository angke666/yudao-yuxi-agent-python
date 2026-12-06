from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from scripts.examples.document_summary import graph as example
from yuxi.modules.agents.runtime.context import BaseContext
from yuxi.modules.agents.runtime.middlewares import authorization


class EchoStatsModel(BaseChatModel):
    """将实际模型请求及已知用量返回给测试。"""

    requests: list[list[tuple[str, str]]] = Field(default_factory=list, exclude=True)

    @property
    def _llm_type(self):
        return "test-stats"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.requests.append([(msg.type, msg.text) for msg in messages])
        reply = AIMessage(
            content=messages[-1].text,
            id=f"model-response-{len(self.requests)}",
            usage_metadata={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
        )
        return ChatResult(generations=[ChatGeneration(message=reply)])


@pytest.fixture
def scoped_run(monkeypatch):
    @asynccontextmanager
    async def db_session():
        yield None

    context = BaseContext(uid="employee", thread_id="example-thread", run_id="first-run", model="fixture:model")
    context._runtime_prepared = True
    monkeypatch.setattr(example, "get_langgraph_checkpointer", lambda _: InMemorySaver())
    model = EchoStatsModel(metadata={"yuxi_provider_id": "fixture"})
    monkeypatch.setattr(example, "load_chat_model", lambda *args, **kwargs: model)
    monkeypatch.setattr(authorization.pg_manager, "get_async_session_context", db_session)
    monkeypatch.setattr(authorization, "_refresh_execution_resources", AsyncMock(return_value={}))
    monkeypatch.setattr(authorization, "_require_execution_actor", AsyncMock())
    monkeypatch.setattr(authorization, "refresh_execution_authorization", AsyncMock(return_value={}))
    return context, {"configurable": {"thread_id": context.thread_id}}, model


async def test_measurement_and_run_usage_reach_parent_checkpoint(scoped_run):
    context, config, model = scoped_run
    graph = await example.DocumentSummaryAgent().get_graph(context=context)
    assert set(dict(graph.get_subgraphs())) == {"measure_document", "summarize"}

    inputs = []
    for run_id, text, lines, characters, thread_tokens in [("first-run", "一 二\n\nabc", 2, 5, 7), ("second-run", "X", 1, 1, 14)]:
        context.run_id = run_id
        await graph.ainvoke({"messages": [HumanMessage(content=text, id=run_id)]}, config, context=context)
        state = (await graph.aget_state(config)).values
        inputs.append(text)
        assert [message.text for message in state["messages"] if isinstance(message, HumanMessage)] == inputs
        assert (state["nonempty_lines"], state["characters"]) == (lines, characters)
        reply = state["messages"][-1]
        assert reply.id == f"model-response-{len(model.requests)}"
        facts = f"非空行数为 {lines}，非空白字符数为 {characters}。"
        assert reply.text == facts
        assert model.requests[-1] == [("system", "用一句话向用户说明给定的文本统计结果。"), ("human", facts)]
        usage = state["token_usage"]
        assert usage["current_run_id"] == run_id
        assert usage["run"]["total"]["total_tokens"] == 7
        assert usage["thread"]["total"]["total_tokens"] == thread_tokens
    assert len(model.requests) == 2
    assert authorization.refresh_execution_authorization.await_count == 2


async def test_revoked_identity_stops_before_model_call(scoped_run, monkeypatch):
    context, config, model = scoped_run
    deny = AsyncMock(side_effect=authorization.AgentExecutionRevoked("已撤权"))
    monkeypatch.setattr(authorization, "refresh_execution_authorization", deny)
    graph = await example.DocumentSummaryAgent().get_graph(context=context)
    with pytest.raises(authorization.AgentExecutionRevoked, match="已撤权"):
        await graph.ainvoke({"messages": [HumanMessage(content="demo")]}, config, context=context)
    deny.assert_awaited_once()
    assert model.requests == []
    assert not any(isinstance(message, AIMessage) for message in (await graph.aget_state(config)).values["messages"])
