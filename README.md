![语析 Yuxi 企业智能体平台](.github/media/hero.svg)

[English](README.en.md)

本仓是芋道与 Yuxi 集成项目的 Python Agent 引擎，基于 [xerrors/Yuxi](https://github.com/xerrors/Yuxi) 开发。
Java 接入服务通过引擎 API 发起运行，worker 执行智能体任务、知识检索和工具调用；本仓不替代芋道业务后端。

## 职责边界

| 组成 | 职责 |
| --- | --- |
| Java 后端 | 身份、租户、组织、业务权限与业务事务，接入引擎并处理业务侧用量回执 |
| 本仓 API / worker | 会话与运行状态、异步执行、知识入库与检索、工具与沙盒、产物和执行回执 |
| 业务前端 | 芋道管理与业务入口；本仓 `frontend/` 是引擎界面，不是业务前端仓 |

v0.2.0 托管模式由芋道 System 建人和授权，工作台、创作坊与助手在员工首次访问时分配引擎资源身份。
worker 在模型与工具执行边界向 Java 复核当前授权，授权服务不可用时执行失败；引擎仍负责自身资源的访问边界。
身份、授权和回执机制见[托管执行设计](docs/develop-guides/decisions/implemented/2026-12-06-managed-yudao-execution.md)。

## 三仓布局

三个独立 Git 仓放在普通父目录中，父目录不建仓，也不另建第四个资料仓：

```text
yudao-yuxi/
├── yudao-yuxi-cloud/          # Java 业务后端及 integration 集成说明
├── yudao-yuxi-admin-vue3/     # 业务前端
└── yudao-yuxi-agent-python/   # 本仓：Python 引擎
```

跨仓部署说明与版本锁统一从 [Java 后端 integration](https://github.com/angke666/yudao-yuxi-cloud/tree/main/integration) 进入；引擎内部文档留在本仓 `docs/`。

## 托管部署与版本

- **业务发行 v0.2.0 不等于上游 Yuxi v0.8.0**。代码或镜像中的上游版本号不能代替三仓版本锁。
- 按后端 `integration` 的版本清单检出配套提交并准备部署配置，不使用上游 `v0.8.0` clone 教程部署本业务发行。
- API、worker、app-init 与 Container runner 使用同一发行镜像；生产镜像固定到 digest，入口为 [release_engine.sh](scripts/release_engine.sh) 和 [发行覆盖配置](docker-compose.release.yml)。
- 托管员工通过芋道入口访问，委托与执行授权连接按集成说明配置；独立 Yuxi 的初始超级管理员流程不是托管部署方法。
- 引擎拓扑、备份和第三方组件见[生产部署](docs/advanced/deployment.md)。其中旧版 schema 描述不能代替下文的 v0.2.0 升级规则。

## 代码目录

| 路径 | 内容 |
| --- | --- |
| [backend/yuxi/api/](backend/yuxi/api/) | HTTP API 入口 |
| [backend/yuxi/workers/](backend/yuxi/workers/) | 异步 worker 与健康检查 |
| [backend/yuxi/modules/](backend/yuxi/modules/) | agents、identity、knowledge、workspace 等业务域 |
| [backend/yuxi/infrastructure/](backend/yuxi/infrastructure/) | 数据库、存储等基础设施 |
| [backend/yuxi/bootstrap/](backend/yuxi/bootstrap/) / [migrations/](backend/yuxi/migrations/) | 应用初始化与数据库版本处理 |
| [backend/test/](backend/test/) | 单元、集成和端到端测试 |
| [frontend/](frontend/) / [packages/](packages/) | 引擎界面、CLI 与 Agent 示例 |
| [docker/](docker/) / [scripts/](scripts/) | 容器构建、初始化与发行检查 |
| [docs/](docs/) | 引擎使用、开发与运维文档 |

## 独立引擎本地调试

以下仅用于本仓独立开发环境，不是芋道托管安装流程。需准备 Git、Docker Engine、Compose v2 和可用模型 API；使用独立空数据目录，不连接现有业务数据。
在已检出的本仓根目录执行：

```bash
./scripts/init.sh
docker compose --profile container config --quiet
docker compose --profile container up --build -d
docker compose --profile container ps
curl --fail http://localhost:5050/api/system/ready
```

Windows 初始化使用 PowerShell 的 `.\scripts\init.ps1`。macOS / Windows 使用 Docker Desktop 的 Linux 容器模式并允许目录共享。
初始化脚本要求 `SILICONFLOW_API_KEY`，生成应用安全密钥、runner 密钥和实例标识；已有 `.env` 应保留原有密钥，勿用模板覆盖。
默认 Container 需要 `SANDBOX_BACKEND=container` 和 `--profile container` 配套使用。

默认引擎界面为 <http://localhost:5173>，API 文档为 <http://localhost:5050/docs>。
独立环境的管理员初始化、模型配置与真实任务检查见[快速开始](docs/intro/quick-start.md)；该页的上游检出步骤不适用于本项目版本锁。
`/api/system/health` 只表示存活，`/api/system/ready` 表示接流量前置条件，不证明业务链路已验收。

## 运行与数据库升级边界

- 本仓开发拓扑以 [docker-compose.yml](docker-compose.yml) 为准。知识工具通过容器内 `http://api:5050/api/mcp` 访问知识服务，不能把宿主机单独启动 API 当作完整拓扑。
- 引擎持久状态与 checkpoint 存于 PostgreSQL；Redis 用于队列、短期事件和缓存，不拥有最终业务状态。
- Container 共享宿主内核，适合本地调试与单租户可信代码，不适合不可信多租户执行；默认禁止沙盒联网。强隔离部署见 [Container 边界](docs/advanced/container-sandbox.md) 与 [Cube 运维](docs/advanced/sandbox-operations.md)。
- 生产入口配置 TLS；数据库、对象存储管理端口和委托连接留在受控网络。配置与凭据不入库，不让多套环境同时写同一状态目录。
- **v0.2.0 要求 business schema 3、knowledge schema 2**；公开发行 v0.1.0 的 business schema 为 2。当前 [初始化器](backend/yuxi/migrations/main.py) 支持空库初始化及 `2/2 → 3/2` 升级，其他历史版本不能直接套用。
- 升级前备份整套数据、配置与密钥，停止接收新任务并等待活动任务结束；停 API / worker，以目标发行的 app-init 完成初始化或升级，成功后再启动同版 API / worker。失败时不要绕过初始化或手改版本标记。
- schema 升级后的回退不能只切回旧代码；须按配套部署说明恢复兼容的整套备份。

## 文档与开发入口

- [架构说明](ARCHITECTURE.md)：模块与状态归属；开发前阅读根目录及目标子树的 `AGENTS.md`。
- [贡献与开发指南](docs/develop-guides/contributing.md) / [测试规范](docs/develop-guides/testing-guidelines.md)：开发拓扑与分层验证，命令在本仓执行。
- [公开 Agent API 入门](docs/intro/agents-api-quickstart.md) / [CLI](docs/intro/cli.md)：调用示例；托管接入仍以后端集成契约为准。
- [模型配置](docs/intro/model-config.md) / [知识库](docs/intro/knowledge-base.md)：模型接入与检索使用。
- [Agent 后端开发](docs/agents/agent-backend-development.md)：Agent 与扩展实现。
- 文档工程位于 [docs/package.json](docs/package.json)，已有依赖时可用 `pnpm --dir docs run dev` 预览、`pnpm --dir docs run build` 构建；文档构建不能代替业务测试。

## 来源与许可

本仓基于 [Yuxi](https://github.com/xerrors/Yuxi)，项目与自有集成代码采用 [MIT License](LICENSE)。保留 Yuxi Project Contributors、angke666 and contributors 的版权声明及源码中的第三方归属。
第三方依赖和 Compose 组件遵循各自许可，不能统一视为 MIT；再分发或商业部署前按实际镜像版本核对许可、对应源码义务，见[第三方组件和许可证](docs/advanced/deployment.md#第三方组件和许可证)。

沿用的实现与文档参考来源：

- [LightRAG](https://github.com/HKUDS/LightRAG)：早期图谱构建与检索思路。
- [DeepAgents](https://github.com/langchain-ai/deepagents)：深度智能体框架。
- [DeerFlow](https://github.com/bytedance/deer-flow)：沙盒智能体架构思路。
- [RAGFlow](https://github.com/infiniflow/ragflow)：文档分块策略。
- [LangGraph](https://github.com/langchain-ai/langgraph)：智能体编排基础。
- [QwenPaw](https://github.com/agentscope-ai/QwenPaw)：模型配置与个人文件区域设计。
