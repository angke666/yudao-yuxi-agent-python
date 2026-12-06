"""固定步骤与嵌套子图的文本统计示例，供部署者复制到自己的后端包。"""

from langchain.agents import create_agent
from langchain.agents.middleware import wrap_model_call
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from yuxi.infrastructure.postgres.checkpointer import get_langgraph_checkpointer
from yuxi.infrastructure.postgres.manager import pg_manager
from yuxi.modules.agents.runtime import BaseAgent, BaseContext, load_chat_model
from yuxi.modules.agents.runtime.checkpoint_cleanup import CheckpointCleanupModel
from yuxi.modules.agents.runtime.middlewares.authorization import RuntimeAuthorizationMiddleware
from yuxi.modules.agents.runtime.middlewares.token_usage import TokenUsageMiddleware, TokenUsageState
from yuxi.modules.agents.runtime.state import BaseState


class DocumentState(TokenUsageState, BaseState):
    """在父图和统计子图间传递本次文本的统计值。"""

    line_lengths: list[int]
    nonempty_lines: int
    characters: int


def measure_document():
    """按行统计非空行数和非空白字符总数。"""

    def count_lines(state: DocumentState):
        return {"nonempty_lines": sum(length > 0 for length in state["line_lengths"])}

    def count_characters(state: DocumentState):
        return {"characters": sum(state["line_lengths"])}

    measure = StateGraph(DocumentState)
    measure.add_sequence([count_lines, count_characters])
    measure.add_edge(START, "count_lines")
    measure.add_edge("count_characters", END)
    return measure.compile()


class DocumentSummaryAgent(BaseAgent):
    """从本轮文本计算数值，再由角色配置的模型向用户解释。"""

    name = "文本统计助手"
    description = "统计本轮输入的非空行数和非空白字符数。"

    async def get_graph(self, *, context, checkpoint_only=False, **kwargs):
        """装配父图和子图，取消服务可仅构图以读取 checkpoint。"""
        if not checkpoint_only and not getattr(context, "_runtime_prepared", False):
            raise ValueError("构图需要已准备的 Context")

        def read_document(state: DocumentState):
            document = state["messages"][-1]
            if not isinstance(document, HumanMessage) or not document.text.strip():
                raise ValueError("请提交要统计的文本。")
            lengths = [sum(not char.isspace() for char in line) for line in document.text.splitlines()]
            return {"line_lengths": lengths}

        @wrap_model_call
        async def only_measurements(request, handler):
            """保留图中的会话历史，只把本轮数值交给模型。"""
            facts = f"非空行数为 {request.state['nonempty_lines']}，非空白字符数为 {request.state['characters']}。"
            return await handler(
                request.override(
                    system_message=SystemMessage(content="用一句话向用户说明给定的文本统计结果。"),
                    messages=[HumanMessage(content=facts)],
                )
            )

        model = (
            CheckpointCleanupModel()
            if checkpoint_only
            else load_chat_model(context.model, session_id=context.thread_id, uid=context.uid, max_retries=0)
        )
        summarize = create_agent(
            model=model,
            state_schema=DocumentState,
            context_schema=BaseContext,
            middleware=[RuntimeAuthorizationMiddleware(), only_measurements, TokenUsageMiddleware()],
        )

        workflow = StateGraph(DocumentState)
        workflow.add_node("read_document", read_document)
        workflow.add_node("measure_document", measure_document())
        workflow.add_node("summarize", summarize)
        workflow.add_edge(START, "read_document")
        workflow.add_edge("read_document", "measure_document")
        workflow.add_edge("measure_document", "summarize")
        workflow.add_edge("summarize", END)
        return workflow.compile(checkpointer=get_langgraph_checkpointer(pg_manager))
