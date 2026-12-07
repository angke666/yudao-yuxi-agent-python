# yudao-yuxi-agent-python

[中文](README.md)

This repository is the Python Agent engine for the Yudao–Yuxi integration, based on [xerrors/Yuxi](https://github.com/xerrors/Yuxi).
The Java integration service starts runs through the engine API; workers execute agents, knowledge retrieval, and tool calls. This repository does not replace the Yudao business backend.

## Responsibilities

| Component | Responsibility |
| --- | --- |
| Java backend | Identity, tenants, organizations, business permissions and transactions; engine integration and business-side usage receipts |
| Engine API / workers | Sessions and run state, asynchronous execution, knowledge ingestion and retrieval, tools and sandboxes, artifacts and execution receipts |
| Business frontend | Yudao administration and business entry points; this repository's `frontend/` is the engine UI, not the business frontend repository |

In managed release v0.2.0, Yudao System provisions employees and permissions. Engine resource identities are allocated on an employee's first visit to the workspace, creation studio, or assistant.
Workers recheck current authorization with Java at model and tool execution boundaries and fail if the authorization service is unavailable. The engine still enforces access to its own resources.
See the [managed execution design](docs/develop-guides/decisions/implemented/2026-12-06-managed-yudao-execution.md) for identity, authorization, and receipts.

## Three-repository layout

Keep three independent Git repositories under an ordinary parent directory. The parent is not a repository, and there is no fourth documentation repository:

```text
yudao-yuxi/
├── yudao-yuxi-cloud/          # Java backend and integration documentation
├── yudao-yuxi-admin-vue3/     # Business frontend
└── yudao-yuxi-agent-python/   # This repository: Python engine
```

Cross-repository deployment instructions and version locks live in the [Java backend's integration directory](https://github.com/angke666/yudao-yuxi-cloud/tree/main/integration). Engine documentation remains in this repository's `docs/`.

## Managed deployment and versions

- **Business release v0.2.0 is not upstream Yuxi v0.8.0.** Upstream version strings in code or images do not replace the three-repository version lock.
- Check out matching commits and prepare deployment configuration using the backend's `integration` release manifest. Do not deploy this business release using the upstream `v0.8.0` clone tutorial.
- API, workers, app-init, and the Container runner use the same release image. Pin production images by digest; see [release_engine.sh](scripts/release_engine.sh) and the [release override](docker-compose.release.yml).
- Managed employees access the engine through Yudao. Configure delegation and execution authorization according to the integration instructions; standalone Yuxi superadmin setup is not the managed deployment procedure.
- See [production deployment](docs/advanced/deployment.md) for engine topology, backups, and third-party components. Its older schema descriptions do not replace the v0.2.0 upgrade rules below.

## Code layout

| Path | Contents |
| --- | --- |
| [backend/yuxi/api/](backend/yuxi/api/) | HTTP API entry points |
| [backend/yuxi/workers/](backend/yuxi/workers/) | Asynchronous workers and health checks |
| [backend/yuxi/modules/](backend/yuxi/modules/) | Domains including agents, identity, knowledge, and workspace |
| [backend/yuxi/infrastructure/](backend/yuxi/infrastructure/) | Database, storage, and other infrastructure |
| [backend/yuxi/bootstrap/](backend/yuxi/bootstrap/) / [migrations/](backend/yuxi/migrations/) | Application initialization and database version handling |
| [backend/test/](backend/test/) | Unit, integration, and end-to-end tests |
| [frontend/](frontend/) / [packages/](packages/) | Engine UI, CLI, and Agent examples |
| [docker/](docker/) / [scripts/](scripts/) | Container builds, initialization, and release checks |
| [docs/](docs/) | Engine usage, development, and operations documentation |

## Standalone local engine development

The following is for standalone development only, not a Yudao-managed installation. Prepare Git, Docker Engine, Compose v2, and a working model API. Use separate empty data directories, not existing business data.
Run from the root of this repository after checking it out:

```bash
./scripts/init.sh
docker compose --profile container config --quiet
docker compose --profile container up --build -d
docker compose --profile container ps
curl --fail http://localhost:5050/api/system/ready
```

On Windows, initialize with `.\scripts\init.ps1` in PowerShell. On macOS / Windows, use Docker Desktop's Linux container mode and allow directory sharing.
The initialization script requires `SILICONFLOW_API_KEY` and generates application secrets, a runner token, and an instance identifier. Preserve existing secrets in `.env`; do not overwrite them with a template.
The default Container setup requires both `SANDBOX_BACKEND=container` and `--profile container`.

The default engine UI is <http://localhost:5173>; API documentation is at <http://localhost:5050/docs>.
See the [quick start](docs/intro/quick-start.md) for standalone administrator initialization, model configuration, and a real task check. Its upstream checkout instructions do not apply to this project's version lock.
`/api/system/health` indicates liveness; `/api/system/ready` checks prerequisites for accepting traffic. Neither proves business acceptance.

## Runtime and database upgrade boundaries

- [docker-compose.yml](docker-compose.yml) defines the development topology. Knowledge tools access the knowledge service through `http://api:5050/api/mcp` inside the container network; a host-only API process is not the complete topology.
- Engine durable state and checkpoints reside in PostgreSQL. Redis handles queues, short-lived events, and caches, not final business state.
- Container shares the host kernel and suits local development and trusted single-tenant code, not untrusted multi-tenant execution. Sandbox networking is disabled by default. See [Container boundaries](docs/advanced/container-sandbox.md) and [Cube operations](docs/advanced/sandbox-operations.md) when stronger isolation is needed.
- Configure TLS for production entry points. Keep database and object-store management ports and delegation connections on controlled networks. Do not commit configuration secrets or let multiple environments write to the same state directory.
- **v0.2.0 requires business schema 3 and knowledge schema 2**; public release v0.1.0 used business schema 2. The current [initializer](backend/yuxi/migrations/main.py) supports empty databases and `2/2 → 3/2` upgrades, not arbitrary historical versions.
- Before upgrading, back up the complete data set, configuration, and secrets; stop accepting tasks and drain active work. Stop API / workers, run app-init from the target release, and start matching API / workers only after it succeeds. Never bypass failed initialization or edit version markers manually.
- After a schema upgrade, reverting code alone is not a rollback. Restore a compatible complete backup according to the matching deployment instructions.

## Documentation and development

- [Architecture](ARCHITECTURE.md): modules and state ownership. Read root and relevant subtree `AGENTS.md` files before development.
- [Development guide](docs/develop-guides/contributing.md) / [testing guidelines](docs/develop-guides/testing-guidelines.md): development topology and layered verification; run commands in this repository.
- [Public Agent API quick start](docs/intro/agents-api-quickstart.md) / [CLI](docs/intro/cli.md): usage examples; managed integration still follows the backend's integration contract.
- [Model configuration](docs/intro/model-config.md) / [knowledge bases](docs/intro/knowledge-base.md): model setup and retrieval usage.
- [Agent backend development](docs/agents/agent-backend-development.md): Agent and extension implementation.
- The documentation project is defined in [docs/package.json](docs/package.json). With dependencies already available, use `pnpm --dir docs run dev` to preview and `pnpm --dir docs run build` to build. A documentation build does not replace business tests.

## Origin and licensing

This repository is based on [Yuxi](https://github.com/xerrors/Yuxi). The project and its integration code use the [MIT License](LICENSE). Retain the notices for Yuxi Project Contributors, angke666 and contributors, and third-party attributions in the source.
Dependencies and Compose components retain their own licenses; they are not all MIT. Before redistribution or commercial deployment, check licenses and corresponding-source obligations for the actual image versions. See [third-party components and licenses](docs/advanced/deployment.md#第三方组件和许可证).

Retained implementation and documentation references:

- [LightRAG](https://github.com/HKUDS/LightRAG): early graph construction and retrieval ideas.
- [DeepAgents](https://github.com/langchain-ai/deepagents): deep agent framework.
- [DeerFlow](https://github.com/bytedance/deer-flow): sandbox agent architecture ideas.
- [RAGFlow](https://github.com/infiniflow/ragflow): document chunking strategies.
- [LangGraph](https://github.com/langchain-ai/langgraph): agent orchestration foundation.
- [QwenPaw](https://github.com/agentscope-ai/QwenPaw): model configuration and personal file area design.
