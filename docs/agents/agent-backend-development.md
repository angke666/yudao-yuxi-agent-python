# 开发智能体后端

本页面向需要在 Yuxi 中新增或维护 Agent 后端的贡献者。它只讲代码装配；配置字段、权限和运行时上下文分别见[配置智能体](./agents-config.md)和[Agent 运行时上下文](../mechanisms/agent-runtime.md)。

## 新增预置角色

内置“知识库问答”（`knowledge-base-qa`）复用 `ChatbotAgent`，启用并预加载 `knowledge-base` Skill，使用默认提示词和现有知识库访问范围。可在智能体配置中查看其技能与预加载选择。

仅改变提示词、模型或能力选择时，在 `backend/yuxi/modules/agents/presets/` 新增一个 Python 文件并导出 `PRESET`。发现逻辑递归读取文件，角色类型仍由 `backend_id` 决定：

```python
from yuxi.modules.agents.presets import AgentPreset

PRESET = AgentPreset(
    slug="report-assistant",
    name="报告助手",
    description="根据材料整理报告。",
    backend_id="ChatbotAgent",
    context={
        "system_prompt": "根据用户材料生成结构清晰、来源可核对的报告。",
        "skills": ["chat-widgets"],
    },
)
```

`context` 复用[智能体配置](./agents-config.md)字段；长提示词可以直接使用 Python 多行字符串。角色模块只声明配置，不执行外部操作。协作成员默认继承派发方配置，显式选择 Agent 时使用目标配置，详见[会话协作](./session-cooperation.md#身份与创建)。

`app-init` 部署任务按文件名发现所有非下划线开头的 Python 模块，校验定义类型、重复 slug 和后端存在性，再初始化数据库记录。新增角色无需修改注册清单、repository 或启动调用。模块导入失败、缺少 `PRESET`、重复 slug 或不存在的后端会使部署初始化失败，API 与 worker 等待初始化成功后启动。

预置角色仅在 slug 不存在时创建，已有名称、提示词和能力配置保留；修改源码不会覆盖管理员定制。默认智能助手另行维护默认与共享约束。发布代码并成功执行 `app-init` 后，在智能体管理页核对新增角色的名称、后端和能力配置；部署步骤见[部署参考](../advanced/deployment.md)。

## 后端放在哪里

Agent 定义保存角色配置，执行后端提供 Context schema、构图、流式执行与恢复接口。执行后端按运行 Context 装配模型、工具和 middleware；沙盒文件与命令能力由 `runtime/sandbox/` 提供，文件工具策略由 `runtime/middlewares/filesystem.py` 拥有。Context 在 `runtime/context.py` 保留知识库选择，资源选项和工具读取经 HTTP MCP 取得；Knowledge 侧每次调用复查当前读取权限与会话范围，见[知识库机制](../mechanisms/knowledge-base.md#agent-如何看到知识库)。共享 Skill 投影由 extensions/skills 的运行时入口在每次构图前刷新。

随服务发布的 Agent 后端放在：

```text
backend/yuxi/modules/agents/runtime/agent_backends/<your_agent>/
├── __init__.py
├── context.py
└── graph.py
```

执行后端由 `yuxi/modules/agents/runtime/agent_backends/__init__.py` 中的显式字典注册：

```python
AGENT_BACKENDS = {
    "ChatbotAgent": ChatbotAgent,
}
```

新增后端时显式导入其类并添加字典条目。字典键是持久配置与接口使用的稳定后端 ID，Python 类重命名不改变该 ID；仅增加目录或导出类不会启用后端。修改注册表时审查执行图、中间件和运行边界，并验证已有配置仍可解析。

`get_agent_backend(backend_id)` 每次创建一个轻量后端对象，`list_agent_backend_info()` 查询已注册后端的基础信息。后端不持有用户、线程或 Graph 缓存；运行状态由本次 Context、Graph 和 middleware 持有。`get_graph(context=...)` 每次构建独立执行图，知识库增删无需重载后端。未知 ID 抛出 `AgentBackendNotFoundError`；接入用例与后端配置接口将该错误转换为 HTTP 404，worker 执行边界按现有失败流程收敛。

后端的 `get_info()` 返回名称、能力与配置描述，不自行生成后端 ID。新增构图逻辑时验证两次运行分别使用各自的 Context 和资源。

## 构图上下文

模型后端使用 `load_chat_model(context.model, session_id=context.thread_id, uid=context.uid)` 建立模型，再交给带运行授权和用量中间件的 `create_agent`。父图需要保留模型子图返回的 `messages` 和 `token_usage`，worker 才能把本轮模型输出和用量结算到对应 Run。

worker 和主动压缩在执行入口显式调用 `prepare_agent_runtime_context`，为 Context 追加工作区提示词、按当前用户过滤资源，并在模型为空时补齐系统默认模型。`get_graph(context=...)` 只消费准备后的对象。独立调用同样先创建 `context_schema()`，用 `update_config` 装载持久配置、用 `update` 注入已授权身份和运行覆盖，再 await 准备函数；流和 invoke 接口只接受 `context`，不接收配置字典。

## 固定流程与子图示例

客服等对话角色可以直接绑定 `ChatbotAgent`、业务工具和 Skill，让模型逐轮选择动作。必须先校验再计算、质检通过才交付的业务，可以用 `StateGraph` 的节点和条件边规定执行顺序。需要把一段多步骤流程交给父图调用时，将编译后的子图作为节点挂入。面向用户注册的是顶层后端的 `backend_id`。

仓库中的[文本统计示例](https://github.com/angke666/yudao-yuxi-agent-python/blob/main/backend/scripts/examples/document_summary/graph.py)演示这个结构。父图读取本轮文本，把统计工作交给 `measure_document` 子图，再调用只读的 `summarize` 模型子图。该子图发给模型的消息只有固定说明与本轮的两项统计值，原文和历史保存在父图 checkpoint。后者复用 `RuntimeAuthorizationMiddleware` 在模型请求边界复查身份，并由 `TokenUsageMiddleware` 将供应商用量写入父图共享的 state。两个编译子图都继承父图的 PostgreSQL checkpointer。

1. 在仓库根目录将示例复制到业务后端包：

   ```sh
   mkdir -p backend/yuxi/modules/agents/runtime/agent_backends/document_summary
   cp backend/scripts/examples/document_summary/graph.py backend/yuxi/modules/agents/runtime/agent_backends/document_summary/graph.py
   touch backend/yuxi/modules/agents/runtime/agent_backends/document_summary/__init__.py
   ```

2. 在上述注册表导入 `from .document_summary.graph import DocumentSummaryAgent`，并在 `AGENT_BACKENDS` 中加入 `"DocumentSummaryAgent": DocumentSummaryAgent`。把同一版本部署到 API 和 worker。
3. 在智能体管理中创建角色并选择该后端和已启用的聊天模型，或以管理身份调用 `POST /api/agent`，填写 `name`、`slug`、`backend_id` 和 `config_json.context.model`。给调用方授予角色读取权限，按[公开 API 快速开始](../intro/agents-api-quickstart.md)创建会话。传入两行文本“第一行”和“第二行”，本轮统计为 2 个非空行、6 个非空白字符。
4. 在开发环境的 `backend` 目录执行 `uv run --group test pytest test/unit/agents/test_document_summary_example.py`，可单独检查子图拓扑、同一线程第二轮的统计、撤权中止和最终 checkpoint 里的本轮用量。

最终节点将本轮模型返回的消息原样写回 `messages`。worker 用该消息 ID 与当前 Run 的模型调用记录对账，再发布员工能回读的最终答复。直接构造 `AIMessage(content=...)` 缺少这项执行事实，会导致 Run 结算失败。业务系统保存规则产生的单号、金额、文件及审批结果，提供可核对的回执。模型负责向用户解释回执。

## Context 和配置表单

需要让管理员或用户配置 Agent 行为时，在 `context.py` 扩展 `BaseContext`。字段定义、metadata、权限和保存结构的完整规则由[智能体配置](./agents-config.md#自定义-context-字段)拥有，本页只描述扩展时的代码路径：新增 dataclass 字段后，`get_configurable_items()` 自动把它暴露给 Agent 详情接口和 `AgentRuntimeConfigForm`，保存值进入 `config_json.context`，`get_graph(context)` 消费准备后的 Context。

不要只在前端添加一个字段，也不要把运行期 ID、worker 身份和权限快照暴露成可保存配置。新增字段后，沿 context_schema → get_configurable_items() → 详情接口 → 配置表单 → `config_json.context` → `get_graph(context)` 的链路检查每一环的测试和文档。

## 中间件和工具

资源权限和默认资源选择在 Graph 创建前处理；模型提示注入、工具动态开放、文件结果处理、state 更新和观测才适合放入 middleware。内置 Agent 的工具可见性和执行注册分为两层：工具可以先进入 ToolNode，再由 Skill 激活状态决定是否让模型看到。

优先复用：

- [工具系统](./tools-system.md) 的注册和目标校验；
- [中间件](./middleware.md) 的装配顺序；
- [Skills 管理](./skills-management.md) 的依赖和激活规则；
- [沙盒机制](../mechanisms/sandbox.md) 的文件和命令边界。

新 middleware 不要绕过 `prepare_agent_runtime_context`，也不要用 Prompt、前端隐藏或 schema omission 代替后端授权。

## 检查清单

- `BaseAgent` 子类在 `AGENT_BACKENDS` 中通过稳定 ID 显式注册；
- `context_schema` 的默认值、字段权限和选项能被前端正确渲染；
- Graph 使用 Yuxi 的模型、工具、文件和 checkpoint 装配入口；
- 工具副作用在执行处验证用户、路径和资源；
- 新的模型可见输入、状态、文件或协议有正向和负向测试；
- 相关 API、机制和用户文档已更新。

## 源码和测试

- [BaseAgent](https://github.com/xerrors/Yuxi/blob/main/backend/yuxi/modules/agents/runtime/base.py)
- [Context](https://github.com/xerrors/Yuxi/blob/main/backend/yuxi/modules/agents/runtime/context.py)
- [Chatbot graph](https://github.com/xerrors/Yuxi/blob/main/backend/yuxi/modules/agents/runtime/agent_backends/chatbot/graph.py)
- [执行后端显式注册](https://github.com/xerrors/Yuxi/blob/main/backend/yuxi/modules/agents/runtime/agent_backends/__init__.py)
- [Agent unit tests](https://github.com/xerrors/Yuxi/tree/main/backend/test/unit/agents)
- [Agent integration/E2E](https://github.com/xerrors/Yuxi/tree/main/backend/test/e2e)

改变持久配置、权限、模型可见输入、Run 生命周期或文件边界时，先按 [Yuxi Spec Loop](../develop-guides/spec-loop.md) 建立相应的决策和验证范围。
