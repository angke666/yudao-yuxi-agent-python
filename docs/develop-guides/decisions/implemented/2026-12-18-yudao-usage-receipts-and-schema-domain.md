# 芋道计量回执的列语义与独立 schema 版本域

## 简介

辅助模型调用曾把随机 UUID 当作运行号、把用途名当作操作号写入回执，导致回执无法关联真实运行；芋道表还占用了上游 business 版本号。本记录确定回执列语义与独立 yudao 版本域。


状态：implemented
类型：bug-fix
Owner：backend/yuxi/modules/agents/services/managed_usage.py

## 问题

辅助模型调用（标题、摘要、标注）写回执时把随机 UUID 存进 `run_id`、把用途名存进 `operation_id`，真实 run 只用于校验，导致回执与 `agent_runs` 永远关联不上。`tenant_usage_page` 遇到一条无效主体就整页抛错，Java 采集器因此永久卡在同一批。托管表占用了上游 `business` 版本号 3，上游下次升版会冲突。

## 决策

### 实现方案

- 回执结构（`migrations/managed_usage.upgrade_managed_usage_v2`）：`yudao_model_receipts` 增加 `purpose`，`run_id` 允许为空，并对 `run_id IS NULL` 的行建立 `operation_id` 唯一部分索引。新辅助回执写入真实 `run_id`、新 UUID `operation_id` 与 `purpose`；补写用量按 `operation_id + purpose` 定位。自动标题（`titles.py`，由 runner 传入当前 Run）、上下文摘要（`summary.py`）与来源标注（`references.py`，取该轮结果 Run）都传入真实 Run；没有 Run 的调用 `run_id` 为空。
- 旧行不改：`tenant_usage_page` 输出 `COALESCE(run_id, 'aux-' || operation_id)`，已投递或待重投的旧回执对 Java 账本主键 `(租户, 引擎实例, engine_run_id, operation_id)` 保持不变，不会重复记账。
- 单条隔离：`tenant_usage_page` 对无效主体不再抛错，返回 `employee/space=null` 与 `invalid` 原因，由 Java 隔离后确认。
- 显式写入取代触发器：移除数据库触发器 `yudao_meter_run`/`yudao_meter_message`、函数 `yudao_record_run` 与视图 `yudao_model_facts`（`upgrade_managed_usage_v2` 负责 DROP 并回填存量）。回执由 `repositories/managed_receipts.record_managed_receipts` 在 Run 终态（`set_terminal_status`、`reconcile_expired_lease`、pending 取消）、输出消息绑定（`set_output_message`）、模型审计完成（`ModelMessageAuditRepository.finish`）与 checkpoint 对账（`_reconcile_model_audit_message`）的同一事务内写入；SQL 与旧触发器一致（仅 `oidc_identities.issuer LIKE 'urn:yudao:tenant:%'` 的终态 Run、`model_audit` 或输出消息、用量需完成且 `token_usage.complete=true`，冲突时只在原值为空时补数并递增修订号；绑定 APP 终端用户的扩展见 `2026-12-18-yudao-unified-usage-outbox.md`）。非 PostgreSQL 的单元测试库与未建回执表的隔离测试库自动跳过。
- 版本域：本记录引入 `yudao` 域并让 `require_current_schema` 要求 `business`、`knowledge`、`yudao` 三域精确匹配；该版本域当前为 3（主体类型与 APP 终端用户列见 `2026-12-18-yudao-unified-usage-outbox.md`）。`migrations/main.initialize_schema` 在一个事务内处理两种既有组合：`business=2`（安装回执并升级）、`business=3` 无 `yudao`（v0.2.0 旧库，补列并登记当前 `yudao` 版本）；其它组合拒绝启动，全新空库直接建到当前结构。上游 `business` 版本号保持为 3，不再承载托管表。

## 替代方案

- 原地改写旧回执的 `run_id/operation_id`：会改变 Java 账本主键，ack 丢失后的重投会被记成新操作，重复计费。
- 继续占用 `business` 版本号：上游升版时版本判断会把托管迁移和上游迁移混在一起。

## 后果

旧辅助回执保留历史格式，只有新回执能关联真实 Run。运行进程要求 `yudao` 域存在，升级必须先执行同版本 app-init。

## 验证

- `test/integration/services/test_schema_migration_version.py::test_v020_upgrade_keeps_legacy_receipt_keys_and_moves_meter_to_yudao_domain`（真实 PostgreSQL 16）：v0.2.0 库重复初始化两次后为 `business=3, knowledge=2, yudao=3`（当前 yudao 版本），经产品函数 `tenant_usage_page` 回读时旧回执键保持 `(legacy-uuid, title)`、新辅助回执为 `aux-<操作号>`，`run_id` 为空的同一 `operation_id` 第二次插入被唯一约束拒绝；删除产品代码中的 `COALESCE` 后该用例失败。
- 同文件与 `test_database_relation_integrity.py`、`test_app_initialization.py` 的全新库、崩溃恢复、版本拒绝用例按三域断言；`require_current_schema` 缺 `yudao` 时报 `yudao=missing`。
- `test/unit/services/test_managed_usage_page.py`：一页中间夹一条无效主体时返回 3 条、只有中间一条带 `invalid`；在旧实现上该用例因抛错失败。
- `test/integration/services/test_managed_receipts.py`（真实 PostgreSQL）：安装后 `pg_trigger` 无 `yudao_%` 触发器且无 `yudao_model_facts` 视图；Run 运行中不产生回执，失败终态结算后 `tenant_usage_page` 读到 1 条含 token 的回执，重复结算不增行；终态后迟到的用量经显式写回使修订号加一。去掉 `set_terminal_status` 内的显式写入调用后前两条用例失败。
