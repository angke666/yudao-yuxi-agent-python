# 芋道托管执行授权的缓存、重试与配置校验

## 简介

托管员工在模型和工具边界回查芋道授权时，原实现没有缓存、重试和启动配置校验，一次网络抖动就会把运行标成失败。本记录说明缓存、有限重试与撤权/不可用的区分方式。


状态：implemented
类型：architecture
Owner：backend/yuxi/modules/identity/services/yudao_execution.py

## 问题

托管员工在模型与工具的每个边界都同步回查芋道 Java 授权，每次新建连接、5 秒超时、不缓存，任一网络抖动都会让 Run 进入失败终态，且与「芋道明确撤权」无法区分。托管相关环境变量在两处散读，配错要到首个请求才暴露。

## 决策

### 实现方案

- 配置：`infrastructure/runtime_settings.get_studio_bridge_settings()` 统一读取 `YUXI_STUDIO_TENANT_ID`、`YUXI_STUDIO_SIGNING_KEY`、`YUXI_INSTANCE_ID`、`YUXI_YUDAO_AUTHZ_URL`、`YUXI_YUDAO_AUTHZ_KEY`、`YUXI_YUDAO_AUTHZ_CACHE_SECONDS`。全部未设置返回 `None`（关闭委托）；部分设置、密钥短于 32 字符、URL 非 http(s) 时抛错。`bootstrap/environment.load_environment()` 在 API 与 worker 启动时调用一次，配置非法即启动失败。`/api/system/ready` 增加 `studio_bridge` 检查，只校验配置并报告 `disabled | delegated | managed`，不探测 Java 可达性。
- 委托校验：`api/dependencies/studio_identity.verify_studio_assertion` 改从上述设置读取，不再直接读环境变量。计量接口使用 `YUXI_STUDIO_METERING_KEY`（未配置时沿用签名密钥以便分步轮换），员工委托只认签名密钥，两类断言互相不能通过；Java `StudioSettings.Plane.meteringKey` 对应同一把密钥。
- 开户与部门：托管员工开户、空间身份复用与部门同步由 `identity/services/yudao_execution.provision_managed_employee` 在调用方事务内完成，部门写入经 `DepartmentRepository.ensure_id`；API 依赖层只做断言校验与角色上限套用。
- 角色上限：委托角色写入会话 `info`，由 `identity/repositories/users.py` 对 `User` 的 `load`/`refresh` 事件统一套回（`set_committed_value`，不进入待写入状态），同一会话内任何仓储方法或刷新重新装载用户都保持上限，提交时不写入本地账号。
- 执行授权：`require_managed_execution` 只缓存「允许」结果，键为 `(实例, 租户, 员工, 空间)`，值为部门，TTL 取 `YUXI_YUDAO_AUTHZ_CACHE_SECONDS`（默认 30，0 关闭）。拒绝不缓存并清除该键。进程内复用一个 `httpx.AsyncClient`（随事件循环重建）。连接错误、超时与 5xx 最多重试 2 次（0.2 秒、0.8 秒），每次重签一次性 nonce；仍失败抛 `AuthorizationUnavailableError`（`code=yudao_authz_unavailable`），它是 `PermissionDeniedError` 子类，Run 仍按拒绝收敛，但日志与错误码可区分。Java 经全局异常处理器以 HTTP 200 返回业务码：业务码 403 只来自签名、时效、租户或空间校验，记为 `AuthorizationUnavailableError(code=yudao_authz_rejected)`；其它非 0 业务码（如员工停用）与 `allowed=false` 一样视为撤权。网关层的 HTTP 4xx 同样不重试。

- 托管判定：`uid` 的 `oidc:` 前缀只作廉价预筛，是否托管以 `oidc_identities.issuer LIKE 'urn:yudao:tenant:%'` 为准；原生 OIDC 用户即使同样以 `oidc:` 开头也不会回查芋道。

## 替代方案

- 不缓存、每个边界实时回查：撤权即时生效，但 Java 任一抖动都让进行中的 Run 失败，且 Java 承担每 Run 数十次同步调用。
- 授权不可达时放行：违背「拒绝优先」，被撤权员工可能在 Java 故障期间继续执行。

## 后果

撤权最长在 TTL 秒后对进行中的 Run 生效；部署方可将 TTL 设为 0 恢复实时回查。缓存为进程内存，worker 重启后重新回查。`AuthorizationUnavailableError` 仍让 Run 进入失败终态，只是可观察原因不同。

## 验证

- `test/unit/services/test_yudao_execution.py`：同员工同空间 10 次边界只发 1 次 HTTP、schedules 空间单独回查；TTL=0 时撤权立即生效；拒绝不缓存；503→连接错误→200 共 3 次且签名各不相同；持续超时抛不可达错误；业务码 403 记为配置拒绝而非撤权；员工停用业务码记为撤权；HTTP 401 不重试；其他租户身份不访问 Java。缓存键去掉空间、或把 4xx 当作可重试时，对应用例失败。
- `test/unit/config/test_studio_bridge_settings.py`：未配置、部分配置、弱密钥、非法 URL、缺实例号、完整托管与仅委托六类输入。
- `test/unit/services/test_readiness_service.py`：部分配置使 `/ready` 为 `not_ready` 且 `studio_bridge.code=invalid_config`。
- `test/unit/services/test_studio_identity.py`：配置计量密钥后，用签名密钥签的计量断言被拒、计量密钥签的员工委托被拒。
- `test/integration/services/test_delegated_role_scope.py`（真实 PostgreSQL）：`get_by_uid_with_db`、`lock_active_human`、`refresh`、`expire_all` 后重新查询都得到委托角色，提交后库中仍为 `user`，其他会话不受影响；去掉 `load` 或 `refresh` 任一事件钩子用例失败。
- `test/integration/services/test_yudao_provisioning.py`（真实 PostgreSQL）：同一员工 4 个并发首次访问只开一个账号，部门变更与未分部门时的引用正确，不同空间独立身份。
