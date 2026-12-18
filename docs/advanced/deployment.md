# 生产部署

用仓库根目录的 `docker-compose.prod.yml` 和 `.env.prod` 部署一套生产实例。全新部署按「1. 准备生产配置 → 2. 首次启动 → 4. 验证部署」执行；已有正式 `v0.8.0` 部署先读[数据库与文件目录](#_3-数据库与文件目录)，升级需要短暂停机和成套备份。完成标准是 `/api/system/ready` 返回 `ready`，并且用浏览器完成一次真实登录和对话。

本页适用于当前源码。部署稳定版时，按[对应版本指南](https://github.com/xerrors/Yuxi/blob/v0.8.0/docs/advanced/deployment.md)使用配套的 Compose 和镜像，0.8 的功能与不兼容范围见[0.8.0 更新说明](../develop-guides/releases/0.8.0.md)。试用环境使用独立的 PostgreSQL、对象存储、向量索引和用户文件目录，并保留旧部署及其整套备份；重要数据上线前先在备份环境演练[恢复](#停机备份与恢复演练)。后续命令都在仓库根目录执行。

## 前置条件

需要 Docker Engine 28.0 或更高版本、Docker Compose v2.33.1 或更高版本，以及能访问镜像仓库和模型服务的网络；使用本地 GPU OCR 时准备 NVIDIA Container Toolkit。完全离线的环境要先在联网机器上构建全部本地镜像（API、frontend、MinIO、storage-init 和 Container 沙盒镜像），连同 Compose 引用的仓库镜像一起导出并导入离线主机；`scripts/init.sh` 只拉取构建基础镜像和存储服务镜像，不含 aBridge 镜像和沙盒镜像的 `node:24-bullseye-slim` 基础镜像。

生产 Compose 只把 Web 端口发布到所有网卡，其余端口绑定宿主 `127.0.0.1`，维护用 `docker compose exec` 或受控内网入口。

默认端口见 `docker-compose.prod.yml` 的 `ports`；多套环境分别设置端口变量，aBridge 的请求和 WebSocket 转发到 `127.0.0.1:18765`。

Web 容器只监听 HTTP 80，不负责证书。

对外交付或接收登录、OIDC、API Key 请求前必须前置 TLS 反向代理，只提供 HTTPS 地址；HTTP 仅限本机或受控内网调试。

## 1. 准备生产配置

按集成仓库的版本清单检出对应的 Python 发行提交，后续命令均在仓库根目录执行。该版本面向全新部署。

### 用初始化脚本生成

Linux/macOS 可以用 `scripts/init.sh` 准备 `.env.prod`。脚本把环境变量里的同名配置写进环境文件并把权限设为 `600`，补齐缺失的 PostgreSQL、Neo4j、MinIO 凭据、两个应用安全密钥和 runner 认证密钥，最后拉取基础镜像。首次部署使用空状态目录和独立项目名。默认使用 Container 沙盒，先构建镜像并固定 digest，镜像标签与当前源码版本一致：

```bash
export YUXI_ENV_FILE=.env.prod
export YUXI_ENV=production
export COMPOSE_PROJECT_NAME=production
export YUXI_STATE_DIR=./.yuxi/production/state
export YUXI_INSTANCE_ID=Production
export YUXI_PUBLIC_URL=https://yuxi.example.com
export ABRIDGE_PUBLIC_ORIGIN=https://bridge.example.com
export SILICONFLOW_API_KEY='<siliconflow-api-key>'
export SANDBOX_BACKEND=container
export SANDBOX_CONTAINER_IMAGE=yuxi-sandbox:0.8.1.beta2
docker build -f docker/sandbox.Dockerfile -t "$SANDBOX_CONTAINER_IMAGE" .
export SANDBOX_CONTAINER_IMAGE_DIGEST="$(docker image inspect "$SANDBOX_CONTAINER_IMAGE" --format '{{.Id}}')"
YUXI_INIT_NON_INTERACTIVE=1 ./scripts/init.sh
```

脚本当前无条件要求 `SILICONFLOW_API_KEY`：即使生产使用其他供应商，也要提供该变量完成初始化，其他供应商在启动后于「系统管理 → 模型供应商」接入；基础镜像已经就绪时，设置 `YUXI_INIT_SKIP_IMAGES=1` 跳过拉取。重建时脚本保留环境文件里的原有密钥，环境变量优先于文件，用临时环境变量会覆盖已有的生产凭据。无人值守运行时，已有的安全密钥无效会让脚本直接失败，不自动轮换：两个应用安全密钥至少 32 个字符、没有首尾空白和引号，并且不能相同。开关、优先级和模型 Key 的输入方式见[常见配置](../intro/quick-start.md#常见配置)。

### 手动配置

复制模板并收紧权限：`cp .env.template .env.prod && chmod 600 .env.prod`。

至少填写 `POSTGRES_PASSWORD`、`NEO4J_PASSWORD`、`MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`、`JWT_SECRET_KEY`、`API_KEY_DERIVATION_SECRET`。

以及 `SANDBOX_BACKEND`、`SANDBOX_RUNNER_TOKEN`、`YUXI_ENCRYPTION_KEY`、`SANDBOX_POSTGRES_PASSWORD`。

`SANDBOX_CONTAINER_IMAGE`、`SANDBOX_CONTAINER_IMAGE_DIGEST`、`YUXI_INSTANCE_ID`、`YUXI_PUBLIC_URL`、`ABRIDGE_PUBLIC_ORIGIN`。

模型 API Key 按实际供应商填写，沙盒镜像见[Container 沙盒](./container-sandbox.md#配置)。

生产 Compose 会校验必填变量，缺一项就拒绝启动。`JWT_SECRET_KEY` 和 `API_KEY_DERIVATION_SECRET` 必须彼此不同、没有首尾空白，并在重建时保留原值。`SANDBOX_RUNNER_TOKEN` 使用另一个独立随机值。`YUXI_ENCRYPTION_KEY` 供 API 和 worker 解密已保存的凭据。用下面的命令生成随机值和 Fernet 密钥，再把结果安全地写入 `.env.prod`：

```bash
openssl rand -hex 32
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

### 选择沙盒后端

Container 与宿主共享内核，Runner 还挂载宿主 Docker socket，等价于宿主 root 权限，只适用于单租户可信代码。生产必须固定镜像 digest。需要强隔离时显式设置 `SANDBOX_BACKEND=cube`，按[沙盒配置与运维](./sandbox-operations.md#原生执行节点)准备节点、模板和共享挂载，按需设置 `CUBE_ENDPOINT` 和 `CUBE_API_KEY`。两种后端使用相同的启动命令。

### 环境隔离与自定义配置文件

换用其他环境文件时，同时指定 `YUXI_ENV_FILE` 和 `--env-file`，让容器注入与 Compose 插值读同一份配置。

```bash
export YUXI_ENGINE_IMAGE='registry.example.com/team/yuxi@sha256:<实际的64位十六进制摘要>'
YUXI_ENV_FILE=.env.staging scripts/release_engine.sh --profile container config --quiet
YUXI_ENV_FILE=.env.staging scripts/release_engine.sh --profile container up -d --no-build
```

项目名不隔离执行节点和共享挂载，Cube 共享路径另行隔离；复用数据时保持状态目录、节点挂载、实例身份和密钥不变。

换项目名前先停止接收任务，等 Run 和命令清理完并核对原执行环境，再用旧配置执行 `docker compose down`，不加 `-v`。

项目名决定 aBridge 命名卷名称，更名时先把[原数据和凭据卷恢复到新项目](#停机备份与恢复演练)。

## 2. 首次启动

### 固定 API 和 worker 的发行版本

从干净的发行提交构建一次 Python 镜像，构建时传入 `--build-arg VCS_REF="$(git rev-parse HEAD)"`。将镜像推送至自己的镜像仓库，记录仓库返回的 manifest digest。API、worker、app-init 与 Container 沙箱 runner 共用该镜像。生产发布使用下面的固定镜像入口；需要额外的 Compose 配置时将 `-f` 放在子命令前。

```bash
export YUXI_ENGINE_IMAGE='registry.example.com/team/yuxi@sha256:<实际的64位十六进制摘要>'
scripts/release_engine.sh --profile container pull api worker app-init sandbox-runner
scripts/release_engine.sh --profile container build frontend minio storage-init
scripts/release_engine.sh --profile container up -d --no-build --wait
python3 scripts/check_engine_release.py $(scripts/release_engine.sh --profile container ps -q api worker)
```

已有部署先停止接收新任务，等活动任务完成，再按“应用初始化”中的停服务、运行 app-init 和启动顺序执行；各步用同一 `scripts/release_engine.sh` 代替基础 Compose 前缀。校验脚本检查 checkout 提交、OCI revision 标签、容器实际镜像 ID、Python 文件内容与覆盖源码的挂载。注册名相同的标签不能代替上述检查。

知识能力开启时，`/api/system/ready` 实时检查 Milvus。值班监控应对 HTTP 503 或 `signals.knowledge_index.status` 为 warning/error 建立告警。默认最长活动索引作业年龄为 180 秒触发提醒，可通过 `KNOWLEDGE_INDEX_BACKLOG_WARN_SECONDS` 调整。该信号包括显式索引与要求自动索引的导入任务；打开“后台作业”定位具体任务。长期积压仍允许 API 提供其他业务服务。

Compose 自动创建缺失的挂载目录，`storage-init` 在无网络、无平台凭据的轻量容器中设置以下挂载根的权限。API、worker 与 Milvus 必须等待其退出码为 0 才启动；初始化失败时，先检查目录是否只读、宿主文件系统是否允许修改属主，以及部署使用的 UID 映射。

`storage-init` 以 root 在无网络、无平台凭据的轻量容器里设置挂载根的权限，API、worker、app-init、sandbox-runner 和 Milvus 都要等它以退出码 0 结束。初始化失败时，先检查目录是否只读、宿主文件系统是否允许修改属主，以及部署使用的 UID 映射。

`app-init` 以 `1000:1000` 运行，在 PostgreSQL 健康且 `storage-init` 成功后，于数据库锁内初始化空库或核对版本。当前基线是 business 3 / knowledge 2，正式 `v0.8.0` 的基线是 business 2 / knowledge 2；已有库与镜像版本一致时跳过建表，版本不匹配时初始化器拒绝启动。它随后同步系统配置定义、内置模型供应商、Agent、MCP 和 Skill 来源文件，全部步骤成功后 API、worker 和 sandbox-runner 才启动。已有数据按[数据库与文件目录](#_3-数据库与文件目录)的规程离线升级。

### 可选关闭知识库

知识库默认开启。需要停用时，在同一项目叠加关闭配置；PostgreSQL、Redis、MinIO、代码和数据保持原位：

```bash
scripts/release_engine.sh --profile container --profile all up -d --no-build
```

关闭配置把 Milvus、etcd、Neo4j 的副本数设为 0，并为 API、worker 和初始化器设置 `YUXI_KNOWLEDGE_ENABLED=false`；同项目已有的三个容器也会停止，无需删除数据卷。切换前停止提交知识库任务，并等待正在执行的任务结束；意外中断的任务仍按已有租约恢复规则收敛，尚未执行的知识库任务和投影清理意图保留，重新开启后继续处理。

关闭时，API 不初始化知识库执行器，不注册知识库管理、图谱、评估、公开知识库与 `/api/mcp` 路由（这些路径返回 404），系统能力发现报告知识库不可用，智能体配置和会话提及中隐藏知识库插件；Agent 的既有选择、MCP 配置和 Skill 定义仍保留，运行时不向 Agent 提供知识库工具。初始化器仍建立、校验原有两域 Schema 并同步内置内容，不清理知识库记录。

重新开启时使用原有完整命令，不叠加关闭配置：

```bash
scripts/release_engine.sh --profile container -f docker-compose.no-knowledge.yml up -d --no-build
```

确认环境文件中的 `YUXI_KNOWLEDGE_ENABLED` 为 `true` 或未设置，然后检查就绪状态并检索已有文档。该开关不是热切换，修改后需要重新创建 API 和 worker。仅设置环境开关不会停止存储容器，停启本地容器应使用上面的 Compose 叠加配置。

### 共享内容更新与失败重试

每次部署都要执行应用初始化；Schema 没有变化时，它也会同步内置内容。系统配置值、Agent 名称与配置、供应商凭据与地址、MCP 和 Skill 的启用状态，按各业务域的规则保留；由代码拥有的定义和内置 Skill 文件，按当前镜像刷新。初始化只挂载 Skill 来源目录，不访问用户工作区和 Milvus 数据。

涉及数据库版本变化时，先按[数据库升级步骤](#_3-数据库与文件目录)排空命令并备份。更新镜像或内置定义后，在没有活动任务时停止 API、worker 和 Runner，再运行应用初始化并启动消费者：

```bash
scripts/release_engine.sh --profile container up -d --no-build
```

上述更新步骤要求 PostgreSQL 健康、`storage-init` 成功、目标镜像已构建或拉取，每条命令成功后再执行下一条。初始化失败时查看 `app-init` 日志，修正后重跑，不要直接启动消费者绕过失败。新空库建表失败会清理该初始化器留下的半成品；共享内容同步失败会保留已完成的步骤和已有数据，幂等重跑即可补齐剩余内容。多个阶段各自包含独立的事务和文件操作，不保证整体原子回滚。

## 3. 数据库与文件目录

这一节是已有正式 `v0.8.0` 部署的升级路径，全新部署不需要。当前基线是 business 3 / knowledge 2，升级需要短暂停机；空库直接运行目标版本的 `app-init`。

先在旧部署核对发行标签和 PostgreSQL 里的域版本：

```bash
scripts/release_engine.sh --profile container stop api worker
scripts/release_engine.sh --profile container up --no-deps --force-recreate --exit-code-from app-init app-init
scripts/release_engine.sh --profile container up -d --no-build
```

上述更新步骤要求 PostgreSQL 已健康、`storage-init` 已成功且目标镜像已构建或拉取。每条命令成功后再执行下一条。初始化失败时查看 `scripts/release_engine.sh --profile container logs app-init`，修正问题后重跑；不要直接启动消费者绕过失败。新空库建表失败会清理该初始化器的半成品；共享内容同步失败保留已完成步骤和已有数据，通过幂等重跑完成剩余内容。多个阶段包含独立事务和文件操作，不承诺整体原子回滚。

1. **排空任务**。停止接收新请求和定时触发，用旧版完成或取消未结束的任务和[旧协作工具调用](#切换会话协作插件)，排空待消费的 Input 和沙盒命令，等待旧 Runner 完成清理。Cube 部署还须让现有 VM 休眠，Container 部署须确认旧 Run 容器已回收。
2. **确认无残留**。在旧版数据库确认下面的计数为零，再停止旧版。`sandbox_commands` 是旧版的同步命令表，升级会删除它并新建 `session_commands`，所以这项检查只能在旧库执行，旧库里查不到 `session_commands`。离线升级会在事务内再次检查非终态 Run、待消费 Input、可恢复 Turn 和这张表。若仍有占用，请让旧版完成清理后重试，不要删除记录或手工更改状态。

   ```sql
   SELECT count(*) FROM sandbox_commands;
   ```

3. **冷备**。停止写入并执行[冷备规程](#停机备份与恢复演练)的第 1 至 3 步。备份完成后保持 Web、API、worker 和 Runner 停机，单独启动原 PostgreSQL 并等待健康。Compose 命令沿用该实例的环境文件、项目名和叠加配置。

   ```bash
   docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --wait postgres
   ```

4. **迁移**。仅支持从正式 `v0.8.0`（business 2 / knowledge 2）直接升级。保留原工作区和 Skill 挂载，用目标 API 镜像导出、审阅并应用[升级计划](../agents/skills-management.md#从运行依赖升级)。`apply` 在同一事务完成插件配置转换和业务表结构升级。已有 VM 保留原实例与代次；迁移不校验休眠状态，`pause_check_required` 对已有记录默认 false。新旧版本的 API、Worker 和 Runner 不能混跑。
5. **恢复服务**。按[迁移后恢复服务](#迁移后恢复服务)启动目标版本。接流量前核对 business 3 / knowledge 2，确认原会话可访问；使用 Cube 时还要核对已有 VM 的实例标识和代次。

其他版本按匹配标签的规程和成套备份单独处理。回退需恢复旧代码、数据库和同一停写时点的文件。

### 切换会话协作插件

用旧版完成或取消仍有旧协作工具调用的轮次。检查停在 `wait_inputs`、`wait_sessions` 或旧版 `wait(target=...)` 的轮次，以及同一批工具里还有旧协作调用待执行的轮次。旧收件箱中仍有需要处理的定向消息时，请在旧版运行收件会话并确认已处理。新版保留旧收件箱表，停止读取和写入，不会把旧消息重新排队。

从 v0.8.0 升级会删除协作名称和路径列。协作会话缺少标题时沿用原名称。自定义提示词中的 `create_session(name=...)` 请改用 `title`，发送、等待和取消请使用 `thread_id`，移除路径参数。已有会话沿用保存的协作插件选择。需要主动协作时，请按[会话协作说明](../agents/session-cooperation.md#启用会话协作)选择插件并新建会话。

```bash
scripts/release_engine.sh --profile container ps
```

工具命名切换不修改表结构、历史消息或个人凭据，不需要数据迁移。新版拒绝执行缺少逐调用来源记录的旧等待调用，并返回工具错误供模型重新选择；已完成对话可在原线程续聊。回滚前须关闭提交入口、暂停定时触发，用当前版本完成或正常取消所有未结束的 Turn，再停止全部 API 和 worker 切换镜像；旧版不识别来源记录，不能安全恢复新版等待点。

### 沙盒数据库与密钥

每套部署运行一个 `sandbox-runner`，API 和 Worker 经 `SANDBOX_RUNNER_URL` 访问，默认 `http://sandbox-runner:8090`。

两种后端都要独立的随机 `SANDBOX_RUNNER_TOKEN`，由 API、Worker 和 Runner 共享；Runner 只在受信内网提供服务，令牌泄露即可调用内部沙盒操作。

升级时重跑初始化脚本，补齐令牌和内置 PostgreSQL 的 `SANDBOX_POSTGRES_PASSWORD`，手动配置可用 `openssl rand -hex 32` 分别生成；保留原 `YUXI_ENCRYPTION_KEY`，API 和 Worker 靠它读取已有 OAuth 凭据。

内置库由 `app-init` 创建角色 `yuxi_sandbox` 并按后端更新权限；切到 Container 时撤销 Cube 专用授权，更换已有密码时同步轮换角色密码。

外部库设置 `SANDBOX_POSTGRES_URL`，角色权限按[迁移后恢复服务](#迁移后恢复服务)配置。

### 迁移后恢复服务

1. 构建或拉取新版镜像，保持 API、Worker 和 Runner 停机。先运行 `storage-init`，再按[共享内容更新](#共享内容更新与失败重试)运行 `app-init`。两种后端的初始化都会安装或更新计划检查授权函数。
2. 仅使用外部 PostgreSQL 时，请管理员按下文授权范围更新专用角色。Runner 与应用须连接同一数据库和业务 Schema。应用角色需要更新业务表结构、在该 Schema 创建函数、读取 `background_jobs` 和 `scheduled_agent_runs`，重跑时须拥有已安装的授权函数。使用内置库可直接进行第 3 步。
3. Container 部署按[远程 Skill 获取](./container-sandbox.md#远程-skill-获取)核对沙盒镜像及其 digest。Cube 部署按[节点配置](./sandbox-operations.md#原生执行节点)核对节点地址和模板。启动 API、Worker 和 Runner。核对 Runner 的容器健康状态、API 的 `/api/system/ready`、已有会话和知识访问后接流量。

外部库授权以 Runner 授权脚本（`backend/yuxi/migrations/sandbox_role.py`）的 `GRANT` 和 `REVOKE` 为准，按部署替换角色名并撤销旧版多余的整表权限。

Runner 需要业务 Schema 的 `USAGE` 和 `yuxi_schedule_check_owner(text, text, text)` 的 `EXECUTE`；对 `agent_envs`、`agent_runs` 读取指定列。

对 `sandbox_executions` 查询、删除并按列插入和更新；对 `session_commands` 按列读命令和 Workdir，更新输出及游标；旧表 `sandbox_commands` 已随迁移删除。

仅 Cube 部署另需对 `user_sandboxes` 查询、插入和更新，并读取 `agent_runs` 的 `worker_id` 和 `lease_expires_at`。

### 检查 PostgreSQL 会话时区

Compose 自带的 PostgreSQL 默认 UTC，含数据库日志。

换用新配置启动后，保留原数据卷时，没有显式覆盖的新连接也继承 UTC，无需对旧库执行 `ALTER DATABASE`，也无需迁移已存时间戳。

`POSTGRES_URL` 指向外部实例时，Compose 不改其默认设置。

在 API 容器内按应用实际的角色、数据库和连接参数执行 `SHOW TimeZone`，并查 `pg_settings` 中 `TimeZone` 的 `source`；不打印连接串，不改数据库。

连接后另设时区的使用方在其实际会话中检查。

`source` 为 `database`、`user` 或 `database user` 时，在 `pg_db_role_setting` 核对数据库、角色或两者，确认范围后只移除对应设置，不批量改其他数据库或角色。

```bash
scripts/release_engine.sh --profile container logs --tail=200 api worker
scripts/release_engine.sh --profile container logs -f api worker
```

修正后让相关连接池重新建连，再验证 `SHOW TimeZone`；已写错的时间不会因此修复，需单独核查。

## 4. 验证部署

先看容器状态：

```bash
scripts/release_engine.sh --profile container up -d --no-deps --force-recreate postgres
scripts/release_engine.sh --profile container exec postgres df -h /dev/shm
```

生产 Web 入口默认是 `http://<host>/`。部署在反向代理后并配置 TLS 后，应使用 HTTPS。

```bash
curl --fail http://localhost/api/system/health
curl --fail http://localhost/api/system/ready
```

`/api/system/health` 只表示 API 进程存活；`/api/system/ready` 表示启动完成、PostgreSQL 与 Redis 可用，并且兼容 worker 正在提供健康租约，未就绪时返回 HTTP 503，`--fail` 会失败。沙盒不可用时，API 仍可就绪，并在 `components.sandbox` 中报告降级。

就绪接口返回 `ready` 后，再用浏览器完成登录和一次真实对话。健康或就绪状态不能证明知识库、模型、沙盒或外部服务的业务链路正确。

公开头像和智能体图片通过同源 `/minio/public/...` 只读代理访问，代理只接受 GET 和 HEAD，其他 `/minio/` 路径返回 404。知识库等私有 bucket 不经过该代理。不要把 MinIO 的对象 API 或控制台暴露到公网。需要单独的静态资源域名时，设置 `MINIO_PUBLIC_URL`，并在域名侧保持同样的只读限制。

## 维护与故障排查

### 查看日志

```bash
scripts/release_engine.sh --profile container up -d redis
scripts/release_engine.sh --profile container restart worker
```

### 停机备份与恢复演练

这里的步骤适用于同一版本、同一组组件版本的整套状态恢复。备份必须同时包含 PostgreSQL、MinIO、Milvus/etcd、Neo4j、Redis、用户 Workspace、Skills 来源及投影，并单独安全保存环境文件、两个应用安全密钥和镜像版本或 digest。Container 的 Home 与临时软件在容器回收后清除。显式选择 Cube 时，应用目录不包含节点磁盘和 VM Home；要保留用户安装的软件与配置，按[沙盒运维](./sandbox-operations.md#运维与验证)另行备份节点，并保留实例身份与原挂载路径。

1. 关闭外部入口，等待正在执行的 Run、待派发 Input、后台作业和沙盒命令收敛；暂停定时任务的触发来源。确认用户 VM 已空闲，按执行节点的停机规程保存节点状态。
2. 停止 Web、API、worker、Runner 和 aBridge，再停止全部本次部署的存储服务。不要复制仍在写入的 PostgreSQL、etcd、Neo4j 或对象目录。
3. 对配置中的实际状态目录执行冷备份，保留数字属主、文件模式、符号链接和必要的扩展属性；外置共享目录或符号链接目标必须独立纳入同一批备份。同步备份 Compose 项目的 `abridge-data`、`abridge-identity`、`abridge-client`、`abridge-admin` 和 `abridge-host` 命名卷。旧部署若通过 `YUXI_OIDC_PROVIDER_PRIVATE_KEY_FILE` 挂载私钥，还须单独备份该文件。
4. 把备份解到新的空目录，核对文件摘要与数字属主。在首次启动 `identity-init` 前恢复目标项目的命名卷和原有密钥，否则空卷会生成新凭据。所有 bind mount、节点共享路径和实例身份必须与恢复方案一致，不能让新旧实例同时写同一目录。
5. 用相同镜像启动存储、`identity-init`、aBridge、`app-init`、Runner、API、worker 和 Web。核对 aBridge 登录和原有设备授权。核对 Schema、readiness、原用户登录、会话最终结果、反馈、知识文件正文与检索、原始对象字节、图谱及用户文件；再提交一条新对话，确认恢复后的写入链路可用。

以下示例只处理本地状态目录和环境文件。命名卷与外置私钥位于 `STATE_DIR` 之外，需按上面的步骤另行备份和恢复。按现场环境设置绝对路径；环境文件含凭据，备份目录只允许运维身份读取。

```bash
STATE_DIR=/absolute/path/to/yuxi-state
BACKUP_DIR=/absolute/path/to/backup
RESTORE_DIR=/absolute/path/to/empty-restore-state

scripts/release_engine.sh --profile container stop frontend api worker
scripts/release_engine.sh --profile container stop
sudo install -d -m 0700 "$BACKUP_DIR"
sudo tar --numeric-owner --acls --xattrs -cpf "$BACKUP_DIR/state.tar" -C "$STATE_DIR" .
sudo install -m 0600 .env.prod "$BACKUP_DIR/env.prod"
sudo sha256sum "$BACKUP_DIR/state.tar"

sudo install -d -m 0700 "$RESTORE_DIR"
sudo tar --numeric-owner --acls --xattrs -xpf "$BACKUP_DIR/state.tar" -C "$RESTORE_DIR"
```

恢复前复制出独立环境文件并把 `YUXI_STATE_DIR` 指向 `RESTORE_DIR`，使用 Cube 时同步准备节点共享路径；通过 `YUXI_ENV_FILE` 和 `--env-file` 使用该文件。已有 VM 的挂载引用不会随环境变量自动改变，换路径或换节点时必须先验证其映射与节点恢复，不用重建空 VM 冒充保留原环境。完成上述业务回读前，不切换真实入口。合成数据的小规模演练只证明该版本的恢复链路，生产数据量下的恢复时间仍需现场测量。

### 轮换历史默认凭据

更换 `.env.prod` 中的 PostgreSQL、Neo4j 或 MinIO 凭据，不会自动修改已经写入数据卷的服务凭据。请先使用对应服务的官方管理流程修改数据卷内的凭据，再更新 `.env.prod`，重新创建相关服务，并用旧凭据验证登录已被拒绝。不要把真实密码写进命令历史、日志或文档。

PostgreSQL 可以在数据库容器内使用交互式命令修改，避免新密码出现在 shell 历史和进程参数中：

```bash
scripts/release_engine.sh --profile container \
  exec postgres psql -U postgres -d yuxi -c '\password postgres'
```

Neo4j 使用 `cypher-shell` 的当前用户密码修改流程；MinIO 使用 `mc admin` 或部署采用的密钥管理流程。完成轮换后，把新值写入 `.env.prod`，再重建依赖这些凭据的服务：

```bash
scripts/release_engine.sh --profile container \
  up -d --force-recreate postgres graph minio api worker
```

最后分别用新凭据和旧凭据执行一次受控登录验证；API/worker 的 `API_KEY_DERIVATION_SECRET` 也必须保持为持久、独立且至少 32 个字符的值。

### 常用检查顺序

1. `docker compose ps`：确认 Schema 初始化成功、API 与 worker 在运行。
2. `docker compose logs`：从最先失败的服务开始看，不只看最后一条 API 错误。
3. `/api/system/ready`：确认接流量前置条件。
4. 真实登录、对话和文件操作：确认业务链路。
5. 知识库、OCR、Langfuse 等可选能力：单独检查其配置和外部服务。

### Milvus 3 全新部署

Milvus 镜像 `v3.0.2` 与后端锁定的 PyMilvus 3.0.5 配套部署，知识库与图向量通过 `MILVUS_DB` 使用同一个数据库，默认 `yuxi`。Compose 使用 Woodpecker 的对象存储模式，MinIO 固定到支持条件写入的版本；`storage-init` 在 API、worker 和 Milvus 启动前设置各自绑定目录的 UID/GID，初始化失败会阻止启动。

可以丢弃全部数据时，停掉当前 Compose project，在对应环境文件中把 `YUXI_STATE_DIR` 指向一个新的空目录，例如 `/srv/yuxi/state-milvus3`，再重新构建并启动完整拓扑。开发环境使用 `docker-compose.yml`，生产环境使用这里的 `.env.prod` 与 `docker-compose.prod.yml`。新目录会同时重置 PostgreSQL、对象存储、图谱、工作区和向量索引，需要重新初始化管理员、模型供应商和知识库，再上传、解析、索引文档。不要把旧的 PostgreSQL 文件记录和空的 Milvus 索引混用。

检查 `storage-init` 和 `app-init` 已成功退出，并确认 `/api/system/ready` 返回就绪。再按[知识库教程](../intro/knowledge-base.md#_3-验证检索)确认文件为 `indexed`，三个检索模式返回目标文件的片段。集合的模型或 schema 不匹配时会显式报错，查询不会自动删除集合；需要修正部署状态并重新建立知识库。

## 跨域（CORS）

使用[沙盒浏览器](./sandbox-operations.md#打开沙盒浏览器)时，即使前端与 API 同源，也要在 `YUXI_PUBLIC_URL` 或 `YUXI_CORS_ORIGINS` 中明确配置前端来源，WebSocket 握手不接受通配符。生产环境不会默认允许浏览器跨域请求，多个来源用逗号分隔；普通 HTTP 请求在前端与 API 同源时可留空。设置为 `*` 会关闭 CORS credentials 支持，依赖跨域 Cookie 的请求无法携带该登录状态，生产浏览器入口应列出明确来源。修改环境文件后重新创建 API 容器。

## 第三方组件和许可证

Yuxi 本体使用 MIT License。Compose 依赖以独立进程运行，Yuxi 通过公开协议访问它们；第三方组件的许可证不会因为使用 Compose 就变成 MIT。

主要组件与许可证：Neo4j Community `neo4j:5.26.29`（GPL-3.0-only）、MinIO（AGPL-3.0，本地构建）、Milvus `milvusdb/milvus:v3.0.2` 和 etcd `quay.io/coreos/etcd:v3.5.25`（Apache-2.0）。

PostgreSQL `postgres:16`（PostgreSQL License）、Redis `redis:7.4.10-alpine`（RSALv2 / SSPLv1，均非 OSI 许可证）；可选 MinerU 以 `docker/mineru.Dockerfile` 与上游许可证为准。

这些版本都是镜像 tag，只有写死的 tag 才有版本预期，`postgres:16` 随重新拉取可能变化。

清单只覆盖主要镜像本体，不是完整软件物料清单；离线交付前按实际 digest 核对许可证、版权声明和对应源码。

如果向第三方再分发包含 GPL/AGPL 软件的镜像，需要保留许可证文本和上游声明，并按对应许可证第 6 节提供匹配的完整对应源码或有效的书面源码要约。通过网络提供服务、修改 AGPL 组件或把组件集成进同一程序时，义务可能不同，不能只附一个上游链接就视为完成。

需要 Neo4j 企业版功能或商业支持时，新建 `docker-compose.enterprise.yml` 覆盖 `graph` 镜像，并注入 `NEO4J_ACCEPT_LICENSE_AGREEMENT: "yes"`。

先用 `docker compose --env-file .env.prod -f docker-compose.prod.yml -f docker-compose.enterprise.yml config --quiet` 验证合并配置可解析，再合并启动该服务。

```bash
scripts/release_engine.sh --profile container -f docker-compose.enterprise.yml config --quiet
scripts/release_engine.sh --profile container -f docker-compose.enterprise.yml up -d graph
scripts/release_engine.sh --profile container -f docker-compose.enterprise.yml logs --tail=100 graph
```

设置该变量即接受 Neo4j 商业许可，获取与合规由部署方负责；替换镜像不会迁移或改变现有数据卷。
