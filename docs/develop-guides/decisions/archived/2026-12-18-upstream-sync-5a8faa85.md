# 上游 Yuxi 5a8faa85 同步评估与选择性整合

## 简介

2026-12-18 首次评估上游 5a8faa85 时因冲突和 schema 语义冲突只做了选择性吸收，暂缓插件、沙盒、协作与前端新交互。该决定随后被 2026-12-19 的完整合并取代，本记录保留当时的评估背景。


状态：archived
类型：process
Owner：AGENTS.md

## 问题

本仓从上游 `xerrors/Yuxi` 分叉，当前集成基线为 `08b50456`（其父提交 `ba927454`）。上游 `main` 已推进到 `5a8faa85`（2026-12-17），相对基线有 39 个提交、1,487 个文件变化，包含会话指标、沙盒与 CubeSandbox 0.9、aBridge/noVNC、协作插件、计划任务脚本触发、前端目录重整及多项缺陷修复。本仓还删除了上游的插件、aBridge 与部分前端页面/测试，并有自己的托管身份、回执出箱、移动端和工作台宿主适配改动；当前工作树另有未提交改动。

2026-12-18 在临时工作树对 `HEAD` 与 `upstream/main` 做试合并，产生 543 个冲突（其中文档/决策与测试文件占多数，源码冲突 137 个）。上游 0.8.1 还要求把 business schema 从 2 升到 3 并删除 `tool_dependencies`，而本仓已把 business=3 用于自己的业务结构并引入独立 `yudao` 版本域，整树合并会破坏现有升级语义。

## 决策

### 实现方案

- 保留上游 remote 并同步到 `5a8faa85`；暂不整树 merge `upstream/main`，避免把上游 0.8.1 的迁移语义、沙盒/Cube/aBridge 架构和插件体系直接压到本仓。
- 选择性吸收能干净落到本仓当前结构、且与本仓能力兼容的上游修复：
  - `022be4f43`：Office 文档中无位图图表（仅有数据表）不再因缺少 `picture.image` 失败，按顺序消耗 Markdown 占位。
  - `3ed56d07f` 的可独立部分：知识库导出 `format` 查询参数改用 `json_schema_extra`；输入消息固定 `HumanMessage(id=None)`，保持回执指纹；无后缀 PNG/JPEG/WebP/GIF 按内容签名识别为图片预览（共享 `RASTER_IMAGE_EXTENSIONS`）。
  - `9c8c0f065` 的可独立部分：PostgreSQL 引擎 `hide_parameters=True` 避免日志泄露绑定参数；`append_system_prompt` 改由本仓 `modules.models.messages` 提供，不再依赖 DeepAgents 私有 `_utils`；Compose PostgreSQL 健康检查显式 `-h 127.0.0.1`。
- 新增对应单元测试：Office 图表无位图占位、无后缀 PNG 预览；其余改动由现有 `test_agent_input_messages.py`、`test_memory_middleware.py`、`test_cooperation_middleware.py` 覆盖。
- 以下功能暂缓整合，需单独立项评估：
  - 会话按模型统计与流式指标（`0c88d7acd` 等）：本仓已移除 `session_model_metrics` 回调及对应前端面板。
  - 用户管理合并部门目录（`22a4e76ae`）：依赖本仓未保留的 `SystemManageView` 目录布局。
  - 计划任务脚本条件触发（`69cabc1fa`）、协作可选插件（`9bddddd69`）：依赖本仓已删除的插件注册表与插件中间件。
  - 沙盒命令/环境生命周期重构（`7ec65eba5`、`c180b4773`、`bc162a1fb`）、CubeSandbox 0.9（`f972e84d8`）、aBridge/noVNC 与设备授权（`2266f884c`、`2f5a4c188`、`08fee19b0`、`c69360d96`、`9eb99ad55`、`a3fae69e8`）：依赖已删除的 `modules/abridge`、设备前端与插件目录，且需要独立安全验收。
  - 前端智能体并入扩展、协议整理与 5a8faa855 动效/依赖补丁清理：与本仓工作台宿主适配、主题注入和自有页面改动重叠，需逐页回归。
  - 工具调用 ID 去重（`78b8fd88d`）、历史消息保留优先级（`e769bdca2`）及 Agent Demo 依赖升级（`3ed56d07f` 其余部分）：本仓对应中间件/历史服务与上游结构不同或已删除，升级 DeepAgents 需单独验证。

## 替代方案

- 直接 merge `upstream/main`：543 个冲突中大量是本仓主动删除的文档与测试；源码冲突集中在已删除的插件/沙盒/aBridge 目录和宿主适配前端，强行合并会把两条产品线混在一起并破坏 schema 迁移承诺。
- 放弃本仓自有改动对齐上游：会丢失托管身份、回执出箱、工作台宿主适配和管理端三仓集成，不符合本项目目标。

## 后果

- 本仓目前已包含上游修复中的 Office 图表解析、无后缀图片预览、输入消息稳定 ID、日志参数脱敏、系统提示词拼接和 Compose 健康检查改进。
- 上游 0.8.1 的大型能力尚未进入本仓；后续如需要会话指标、沙盒/Cube 或插件体系，应按功能分别建立分支，以本仓当前架构为底移植并补齐迁移与验收。
- 本仓 `business=3` 与上游 0.8.1 `business=3` 语义不同，升级/合并时不能直接套用上游离线迁移脚本。

## 验证

- 上游核对：`git fetch upstream main --no-tags` 后 `git log -1 upstream/main` 为 `5a8faa85`；`git rev-list --count HEAD..upstream/main` 为 39 个提交（2026-12-18 拉取后实测），试合并临时工作树记录 543 个冲突。
- 受影响单测：`pytest test/unit/utils/test_filepreview.py test/unit/knowledge/test_document_parser.py test/unit/services/test_agent_input_messages.py test/unit/middlewares/test_memory_middleware.py test/unit/middlewares/test_cooperation_middleware.py` 通过（共 59 项）。
- 全量验证结果见 `yudao-yuxi-cloud/integration/VALIDATION.md` 的本轮复验行。
