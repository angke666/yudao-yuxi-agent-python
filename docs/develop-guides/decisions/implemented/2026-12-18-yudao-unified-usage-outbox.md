# 芋道计量统一为引擎回执出箱

## 简介

芋道侧模型用量曾有引擎触发器和 Java 账本等多条来源，同一会话在不同入口口径不一致。本记录将计量统一为引擎在运行终态事务内写入的待投递回执出箱。


状态：implemented
类型：architecture
Owner：backend/yuxi/modules/agents/services/managed_usage.py

## 问题

芋道侧模型用量此前有三条来源，口径不一致：

| 入口 | 身份模式 | 当前记账方式 | 结果 |
|---|---|---|---|
| 工作台、创作坊、企业助手 | 托管员工（`urn:yudao:tenant:*`） | 引擎显式写 `yudao_model_receipts`（`repositories/managed_receipts`），Java 采集器拉取并确认 | 入账，可重投 |
| 合同审核 | APP Key 终端用户 | Java `ReviewUsageCollector` 按 `ai_platform_usage_sync` 逐 Run 轮询 Public API 的 `/turns/{id}/usage` | 入账，但只覆盖合同审核 |
| 创作坊、企业助手 | APP Key 终端用户 | 无 | 只在页面展示 token，不入个人账本 |

后果：APP Key 部署下员工的创作坊与助手用量不出现在「我的模型用量」；合同审核的轮询依赖 Java 的运行表，换一个业务入口就要再写一套采集器；不同路径的去重键与补数规则各自维护。

## 决策

### 实现方案

待投递回执从托管员工扩展到绑定芋道租户的 APP 终端用户，Java 只保留一条出箱采集路径。引擎侧由 `managed_usage`、`managed_receipts` 与 `migrations/managed_usage` 拥有回执事实；Java 侧 `UsageReceiptCollector` 与 `UsageLedger` 拥有拉取和账本写入。

- 引擎回执生成：`record_managed_receipts` 在 Run 终态与模型审计落库的同一事务内写入回执，条件为 `oidc_identities.issuer LIKE 'urn:yudao:tenant:%'` 或 `users.user_kind='end_user' AND users.app_id` 属于 `YUXI_YUDAO_APP_TENANTS`；`auxiliary_model_call` 对同一判定写辅助调用回执。新配置为逗号分隔的 `app_id=tenant` 列表，租户必须等于 `YUXI_STUDIO_TENANT_ID`，由 `runtime_settings.get_studio_bridge_settings` 在启动时校验。未登记 APP 的终端用户不产生回执。
- 回执结构与读取：`yudao_model_receipts` 增加 `subject_kind`（`managed`/`app_end_user`，旧行默认 `managed`）与 `end_user_id`，`yudao` schema 版本升到 3。`tenant_usage_page` 对托管主体沿用 `oidc_identities.subject` 的 `employee:space`，对 APP 终端用户输出 `space=<app_id>` 并从 `tenant-<t>-employee-<e>` 解析员工编号；主体无法解析时输出 `employee/space=null` 与 `invalid` 交给 Java 隔离。`acknowledge_usage` 只确认属于当前租户的托管回执或绑定 APP 回执。
- Java 采集：`UsageReceiptCollector` 对所有已配置数据面拉取 `/api/internal/yudao/usage` 并按回执逐条入账或隔离，空间白名单为三个托管空间加该租户在 `ai-workshop.tenants.*.app-id` 与已配置 `ai-review.tenants.*.app-id` 中绑定的 APP。托管空间保持 `app=space`、`engine_app=plane.instanceId()`；APP 回执经 `UsageLedger.recordAppOperation` 处理：会话命中 `ai_platform_run`（按租户、会话与 `release_engine.engine_app`）时沿用轮询路径的 `app`、`engine_app`、`workflow_run_id` 与试算设置，否则以 `app=app_id`、`engine_app=app_id` 记入个人账本并写 `ai_platform_usage_source`。员工与运行归属不一致返回 422 并隔离。
- 合同审核双跑：`ReviewUsageCollector` 照常轮询并通过 `UsageLedger.record` 入账（删除 `ai_platform_usage_sync`），出箱路径写同一主键 `(tenant_id, engine_app, engine_run_id, operation_id)` 但不删除补收登记。`integration/ai-business/contract-review/reconcile_usage.py` 只读比较引擎 `yudao_model_receipts` 与 Java `ai_platform_usage` 的键集合及 token，有差异以非零退出。

## 替代方案

- **Java 为每个入口各写一个轮询采集器**：与合同审核同构，但每个入口要有自己的运行表来知道该拉哪些 Run；创作坊与助手的会话由引擎持有，Java 并不记录 Run，无法轮询。
- **由 Java 在流式结束时同步读取用量**：浏览器断开或 Java 重启会丢账；出箱回执已解决可重投问题。
- **把 APP 终端用户改成托管员工**：会改变 APP Key 模式的认证与数据隔离语义（APP 资源受众、终端用户隔离），超出计量范围。

## 后果

- APP Key 部署的员工需要为数据面配置 `yudao.ai-studio.tenants.<租户>`（含计量密钥）并在引擎配置 `YUXI_STUDIO_*` 与 `YUXI_YUDAO_APP_TENANTS`，才能把 APP 终端用户用量写入个人账本；未配置时行为与之前一致。
- APP 回执的空间字段是 APP 标识；个人账本的「应用」列对非合同审核 APP 显示该标识，合同审核回执仍显示 `contract-review`。
- 辅助调用（标题、摘要、标注）也进入回执与账本；轮询路径读取的公开轮次用量不含这类操作，因此不能直接用公开轮次用量作为合同审核账本的完整对照。现行对账脚本比较的是引擎回执与 Java 账本。
- 引擎与 Java 各自维护 APP 绑定配置：部署时应先配置 Java 的 `ai-workshop`/`ai-review` APP 标识，再开启引擎 `YUXI_YUDAO_APP_TENANTS`。先开引擎时 Java 会把未知 APP 回执隔离后确认，补齐 Java 配置后需要另行处理已隔离回执。
- 下线 `ReviewUsageCollector`、`ai_platform_usage_sync` 与 `WorkflowStore.attach` 的同步登记仍待双跑连续 7 天差异为 0 后另起变更执行；本记录不声称已下线。

## 验证

- 引擎单元：`pytest test/unit/config/test_studio_bridge_settings.py test/unit/services/test_managed_usage_page.py`（29 项）覆盖 APP 租户绑定的合法/非法形态与 APP 终端用户主体映射及无效隔离。
- 引擎集成（真实 PostgreSQL 16）：`pytest test/integration/services/test_managed_receipts.py test/integration/services/test_schema_migration_version.py` 覆盖绑定 APP 终态回执与页面输出、未绑定 APP 无回执、无法解析终端用户标记 `invalid`、APP 回执按租户确认、辅助模型调用回执、v0.2.0 旧库的触发器/视图/函数在升级时删除且旧回执保留并归入 `managed`。
- Java：`UsageReceiptCollectorTest` 12 项（托管与 APP 分支、未绑定 APP 隔离、未知主体类型隔离、非托管数据面拉取）；`WorkflowStoreMySqlTest` 8 项在真实 MySQL 8.4 上验证出箱与轮询同主键去重、出箱不删补收登记、独立 APP 流水与运行归属不一致拒绝；`AiPlatformWiringTest`、`AiPlatformApplicationBootTest` 通过。
- 对账脚本：`python3 -m unittest test_reconcile_usage` 9 项覆盖一致、出箱少报、轮询少报、token 不一致、员工归属不一致、无效主体与外部租户行忽略。
- 对账脚本在真实 PostgreSQL 16 与 MySQL 8.4 夹具上运行：两边一致时退出 0；删除一条引擎回执后退出 1，报告 `missing_in_receipts` 对应键。
- 负向变异：去掉引擎写入回执的 APP 绑定条件后绑定 APP 集成测试失败；关闭 Java 出箱的合同审核运行匹配后同一操作落成两行，MySQL 测试失败。
- 本机真实栈：用工作树引擎（API/worker 容器）与克隆库 `yuxi_j5`、重建的 Java adapter/gateway、本机 MySQL/Redis 与本地模型，经网关真实登录合成员工 `a-staff`。助手与创作坊各完成一次真实模型对话，`/ai-platform/usage/mine/page` 出现 `saas-creation-a` 的新会话记录（Token 7027/7115）；引擎回执 `subject_kind=app_end_user` 已确认且 Java 账本/来源行一致。合同审核一轮进入 failed（本地未起登记簿 MCP），但该轮 8 条模型操作的引擎回执与 Java 账本逐键 token 一致、主键字段对齐且补收登记清除。手动插入 `end_user_id=broken-employee` 的坏回执被隔离到 `ai_platform_usage_quarantine` 并确认。
- 本地补充验收：托管租户 81004 完成撤权 TTL 验证（预热授权缓存→暂停 worker 入队→System 撤销 `ai-platform:assistant:use`→等待 35 秒→恢复 worker→Run 终态 `failed`/「芋道已撤销当前员工的执行权限」、无助手回复）；Java adapter 暂停 3.0 秒期间 Run 等待回查，恢复后 `completed`、无错误；无头 Chrome 走查 5 个页面（创作坊、合同审核、企业助手、我的模型用量、AI 对话工作台）在 1366/1920 与亮/暗共 20 张截图，另有 `/m/agent` 375×812 与 `/m/workbench` 390×844（提示条与跳转可见），审计数据与截图在 `yudao-yuxi-cloud/integration/evidence/v030-local/`。
- 未验证：连续 7 天真实双跑差异为 0 与下线轮询后一周观察；合同审核证据查询/人工确认链路（本地未起合同登记簿 MCP，审核轮次进入 failed，仅验证用量双跑）。
