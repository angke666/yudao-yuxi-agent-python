# 知识入库就绪与积压观测

状态：implemented
类型：bug-fix
Owner：backend/yuxi/modules/system/readiness.py

## 问题

向量库退出后，启动快照仍正常，API 可以返回 ready。要求自动入库的文件停在 parsed，与有意只解析的文件无法通过状态计数区分。

## 决策

### 实现方案

知识能力启用时，就绪检查使用部署的 Milvus URI 和认证令牌发送限时数据库列表请求。传输失败或业务码异常返回 not_ready。PostgreSQL 中处于 pending 或 running 的 knowledge_index 和要求 auto_index 的 knowledge_ingest 用来计算活动数及最长作业年龄。超过 KNOWLEDGE_INDEX_BACKLOG_WARN_SECONDS（默认 180 秒）返回 warning 和 degraded，并在状态变化时写告警与恢复日志。告警持续时间包含正常长任务的处理时间，部署方按文档处理目标设阈值。纯解析与已完成任务不计入，知识能力关闭时跳过这两项检查。

## 替代方案

容器健康和 TCP 连通均无法验证实际 Milvus 请求的应答。仅按 parsed 文件计数会把等待手工入库的文件误报为积压。

## 后果

监控可以从 /api/system/ready 的 checks.milvus 及 signals.knowledge_index 取得脱敏状态。作业积压触发告警，向量库不可用才阻止接流量。进程存活仍由 /api/system/health 表达。

## 验证

就绪服务测试覆盖启动成功后向量库失败、作业积压及关闭知识能力。发行时核对 API 和 worker 的镜像 ID 与源码，并通过测试租户上传、索引和检索新文档。
