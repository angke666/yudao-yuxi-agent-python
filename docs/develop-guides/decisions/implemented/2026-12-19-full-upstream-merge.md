# 完整合并上游 Yuxi v0.8.1 与 v0.2.0 旧库升级

## 简介

2026-12-18 曾评估上游 `5a8faa85` 时因 543 个冲突与 `business=3` 语义冲突而只做选择性吸收，把插件体系、CubeSandbox 0.9、aBridge/noVNC、计划任务脚本触发、会话模型指标和前端新交互都暂缓。后续要求不再保留多条分支，直接把上游最新版整体并入 `main`，并保留本仓托管身份、计量回执、工作台宿主适配和移动端能力。本记录说明合并方式、旧库升级路径和已知验证边界。

## 合并方式

- 以 `upstream/main` 的完整树为底，重放本仓相对 `08b50456` 的自有差异。旧 `ba927454` 作为合并基会被 `08b50456` 的大范围删除误伤，导致上游新增前端模块/后端文件被当作删除冲突。
- 39 个源码/测试/文档冲突逐项合并：后端采用上游安全校验与新插件中间件，恢复本仓 Office 图表容错与无后缀图片识别；文档保留本仓的 AGENTS/README 与发布部署说明，其余指南采用上游；前端采用上游新页面结构，并重新套回芋道宿主所需的 `isHosted`、`granted`、`nativeStorage`、主题注入和 `/station/:section` 适配。
- 上游 `92ff9b98a` 把智能体并入扩展页并移除工具标签，但本仓 Java 菜单仍提供 `tools` 区段，因此恢复 `ToolsCardList.vue` 并在扩展页保留管理员“工具”标签。
- 上游删除的 `mcp_personal_credentials.py`、`cooperation.py` 及过时测试不再恢复；本仓新增的 Office 图表、无后缀图片预览、就绪探针宿主/向量检查和主题测试迁移到合并后的测试结构。

## 旧库升级

合并后的 `business=3` 同时包含上游插件结构和本仓 `yudao=3` 回执域。旧 v0.2.0 库虽然也记录 `business=3`，但缺少 `workspace_recent_files`、`workspace_usage`、`sandbox_executions`、`session_commands` 与 `mcp_servers.code_owned`，并保留旧 Skill 依赖列。`migrations/legacy.py` 在 `initialize_schema` 内按旧库标记执行单事务升级：

- 补齐上游工作区、沙盒执行、会话命令、计划任务与 `agent_state_view` 结构，保留旧计划任务回执并把旧 `sandbox_commands` 清空后替换。
- 把 Skill 文件 frontmatter 中的旧依赖字段移除、重算内容摘要，并把旧配置中的入口 Skill（如 `knowledge-base`）和专属 MCP 选择转换为显式 `plugins`，避免新运行时校验拒绝旧智能体配置。
- 幂等补齐 `yudao_model_receipts` 的用途列、主体类型列和旧触发器清理。

上游原始 v0.8.0 库的插件数据声明迁移仍保留离线 `agent_plugins.py` 流程，不在启动时隐式执行。

## 验证与边界

- 后端：`ruff check yuxi` 通过；针对性单测与真实 PostgreSQL 集成测试（迁移版本、应用初始化、托管回执、托管开户、就绪探针、文件预览、工具审批、Office 图表）通过。完整单测仍有 macOS 缺少 `renameat2` 等 12 个本机环境失败，与本次合并无关。
- 前端：完整 node:test 991 项通过；ESLint 与 `tsc` 通过；`vite build --mode test` 与芋道嵌入模式 `vite build --mode yudao` 构建成功。
- 旧库升级在 `yuxi_j5` 克隆库上实测：版本保持 `business=3/knowledge=2/yudao=3`，新表与列补齐，旧配置转为显式插件。
- 真实本地栈（重建镜像、迁移 `yuxi_j5`、adapter/gateway、引擎 API/worker 与浏览器走查）的最终结果记录在 `yudao-yuxi-cloud/integration/VALIDATION.md`。

---

状态：implemented

类型：process

Owner：AGENTS.md
