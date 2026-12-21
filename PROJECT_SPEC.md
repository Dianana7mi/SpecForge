# SpecForge — 规范驱动的可审计研发 Agent 平台（完整工程实现规格书）

> **致 AI 实施助手（Execution Instructions）**：
> 本文档是 **SpecForge** 项目的唯一架构与实现真值源（Single Source of Truth）。请严格按照第 10 节的 Milestone 顺序分阶段交付，每个阶段必须通过对应的自动化测试与验收标准后，方可进入下一阶段。
> **严禁**使用内存 Mock 替代 PostgreSQL/Qdrant/Redis/Celery/Docker 核心链路，**严禁**绕过文件安全锚点校验、原子收据流程、参数级审批绑定与验证态失效逻辑。

---

## 1. 项目定位与核心目标

### 1.1 产品定位
**SpecForge** 是一个面向企业研发与合规场景的**规范驱动可审计 Coding Agent 平台**，打通：
**企业规范文档（PDF/DOCX/表格）解析与结构化检索 → 规范兼容性前置校验 → 受控代码仓搜索与安全编辑 → 参数级人工审批 → 受限 Docker 沙箱异步跑测 → 双源 Claim-Evidence 证据校验 → 可溯源变更审计报告**。

### 1.2 解决的核心工程问题
1. **外部规范约束与防幻觉**：代码变更必须严格遵循 PRD、API 接口契约表、架构 RFC 或合规规范，明确拦截条件缺失、字段/单位冲突。
2. **真实副作用可控与崩溃一致性**：解决本地文件截断损坏、越权执行、崩溃窗口重复执行副作用、以及中断后盲目重放问题。
3. **验证态可信与全链路可审计**：分离“任务执行态”与“测试验证态”，代码发生新修改后旧测试证据自动失效；最终结论实行静态规范 + 动态实测的双源溯源。

### 1.3 核心落地场景（Demo 与评测锚点）
1. **API 契约 / PRD 变更落地**：上传包含接口字段表、错误码表、兼容性约束的 PDF，Agent 定位并修改代码与单测，沙箱验证通过后输出可溯源 PR 审计报告。
2. **安全 / 合规基线整改**：上传安全或业务规范文档，识别代码违规项，对规范缺失/歧义项显式标记而不盲改，经审批后修复并回归验证。
3. **历史故障复盘驱动修复**：结合历史 Postmortem 文档中的根因与禁止模式，完成缺陷修复并证明未引入历史回归。

### 1.4 非目标（Non-Goals）
- 不支持跳过审批直接向远程 Git 仓库执行 `git push` 或生产环境部署。
- 不追求支持所有编程语言；MVP 优先完整支持 **Python（Pytest）与 TypeScript/Node（Vitest/Jest）** 代码仓。

---

## 2. 技术栈与运行环境约束

| 层级 | 技术选型 | 职责 |
| :--- | :--- | :--- |
| **前端工作台** | Next.js (App Router), TypeScript, Tailwind CSS, `assistant-ui` | 流式对话、规范文档库、参数级审批弹窗、Trace 时间线、双源证据高亮溯源 |
| **后端网关与编排** | Python 3.11+, FastAPI, Pydantic v2, LangGraph | REST API、SSE 流式推送、多租户隔离、宏观状态机编排与预算控制 |
| **文档解析与 RAG** | Docling, Qdrant, Rank-BM25 (版本化 Redis 缓存), Cross-Encoder Reranker | PDF/表格解析、三级索引、Dense+BM25+RRF+重排、结构化过滤 |
| **Agent 执行内核** | 自研 Runtime, JSON Schema (`jsonschema`), MCP SDK, Skills Loader | Responses / Chat Completions 双协议适配、原子收据、锚点编辑、MCP 白名单与按需 Skills |
| **异步与沙箱** | Celery, Redis, Docker SDK (`docker-py`) | 幂等异步文档入库、受限 Docker 测试执行器、分布式锁与缓存 |
| **存储与观测** | PostgreSQL 16 (SQLAlchemy 2.0 + Alembic), JSONL Trace | 业务实体、Checkpoint、收据、审批单、证据图谱、审计日志 |
| **部署与 CI** | Docker Compose, GitHub Actions, Pytest | 一键拉起全栈服务、镜像构建、数据库/队列集成测试与回归测试 |

---

## 3. 系统总体架构与分层边界

### 3.1 核心架构图

```mermaid
flowchart TD
    UI["Next.js + assistant-ui 前端工作台"]
    GW["FastAPI API 网关与多租户隔离层"]

    subgraph L1["宏观编排层 (LangGraph)"]
        Plan["查询分类与任务规划"]
        PreCheck["规范兼容性与冲突检查"]
        Audit["双源 Claim-Evidence 校验与报告生成"]
        Budget["Token / Tool / 超时 / 重试预算与降级"]
    end

    subgraph L2["规范感知 RAG 引擎 (静态证据源)"]
        Ingest["Docling 解析流水线 (Celery 幂等任务)"]
        Index["三级索引: Document / Evidence / Constraint"]
        Retrieve["Qdrant Dense + 版本化 BM25 + RRF + Cross-Encoder"]
    end

    subgraph L3["可审计执行内核 (动态证据源)"]
        Runtime["自研 Tool Runtime (双协议 + JSON Schema + call_id)"]
        Ext["MCP 工具白名单 + Skills 按需加载"]
        SafeEdit["完整读取哈希 + 唯一锚点编辑 + 原子收据"]
        Sandbox["受限 Docker 沙箱执行器 (Celery 异步调度)"]
    end

    subgraph L4["统一持久化、恢复与观测底座"]
        PG["PostgreSQL (Checkpoint / 收据 / 审批 / 证据图谱)"]
        Redis["Redis (Celery Broker / 锁 / 版本化 BM25 缓存)"]
        Trace["JSONL Trace + 验证态失效控制 (Stale Invalidation)"]
    end

    UI <--> GW
    GW --> L1
    L1 <--> L2
    L1 <--> L3
    L2 <--> L4
    L3 <--> L4
```

### 3.2 关键边界规定（必须遵守）
1. **LangGraph vs 自研 Runtime 职责严格分离**：
   - **LangGraph** 负责宏观业务状态流转（节点条件路由、迭代检索、预算控制、降级策略、人工介入挂起/恢复）。
   - **自研 Runtime** 封装为 LangGraph 中 `code_execution` 节点的底层执行内核，负责模型协议适配、严格 JSON Schema 校验、`call_id` 关联、工具白名单、文件安全编辑、原子收据与崩溃恢复核验。**不要**使用 LangChain 默认的无状态 `AgentExecutor` 或自动重试黑盒覆盖安全逻辑。
2. **异步重任务统一走 Celery**：
   - `doc_ingest` 队列：Docling 大文档解析、表格抽取、向量化与 BM25 索引版本刷新。
   - `sandbox_exec` 队列：受限 Docker 容器测试执行与产物采集。
3. **任务态与验证态严格分离**：
   - 任务态记录 Agent 走到哪一步（`running / waiting_approval / degraded / completed / failed`）。
   - 验证态记录当前 `workspace_tree_hash` 是否拥有未过期的测试通过证据（`unverified / passed / failed / stale`）。任何新的写文件操作进入 `committed` 后，旧测试证据必须立即置为 `stale`。

---

## 4. 标准仓库目录结构

```text
specforge/
├── apps/
│   ├── api/                           # FastAPI + LangGraph + Runtime + Celery Worker
│   │   ├── app/
│   │   │   ├── main.py                # FastAPI 入口、路由挂载、生命周期管理
│   │   │   ├── config.py              # Pydantic Settings 配置管理
│   │   │   ├── db/
│   │   │   │   ├── session.py         # PostgreSQL 异步/同步会话与租户隔离上下文
│   │   │   │   ├── models.py          # SQLAlchemy ORM 模型
│   │   │   │   └── migrations/        # Alembic 迁移脚本
│   │   │   ├── api/                   # REST & SSE 路由
│   │   │   │   ├── workspaces.py
│   │   │   │   ├── documents.py
│   │   │   │   ├── runs.py            # 创建运行、SSE 订阅、Checkpoint 恢复
│   │   │   │   ├── approvals.py       # Web 细粒度审批接口
│   │   │   │   └── audits.py          # 审计报告查询、证据溯源、人工修订记录
│   │   │   ├── knowledge/             # 原 PaperMind 核心：规范感知 RAG
│   │   │   │   ├── parser.py          # Docling 正文与表格解析、单元格坐标保留
│   │   │   │   ├── indexer.py         # 三级索引入库 + Qdrant + 版本化 BM25 构建
│   │   │   │   ├── retriever.py       # Dense + BM25 缓存 + RRF + Cross-Encoder + 结构化过滤 + 候选回查
│   │   │   │   └── comparability.py   # 规范兼容性/冲突规则校验器
│   │   │   ├── orchestrator/          # LangGraph 宏观编排
│   │   │   │   ├── state.py           # SpecForgeState 定义
│   │   │   │   ├── graph.py           # 状态图定义与条件路由
│   │   │   │   ├── budget.py          # Token / Tool / 超时 / 重试预算与失败降级
│   │   │   │   └── nodes/             # classify, plan, retrieve_spec, precheck, execute_code, verify_sandbox, audit_claims
│   │   │   ├── runtime/               # 原 Forge 核心：可审计执行内核
│   │   │   │   ├── llm_adapter.py     # OpenAI Responses API & Chat Completions 双协议适配
│   │   │   │   ├── loop.py            # 模型-工具执行主循环与 call_id 关联
│   │   │   │   ├── schema_validator.py# 严格 JSON Schema 参数校验与规范化摘要 (canonical_param_hash)
│   │   │   │   ├── file_ops.py        # 完整读取哈希追踪 + 唯一锚点编辑 + 原子替换 (fsync + os.replace)
│   │   │   │   ├── receipt_store.py   # prepared -> atomic_replaced -> committed 状态机与崩溃对账
│   │   │   │   ├── checkpoint.py      # Checkpoint 持久化 + 恢复前工作区/Provider/工具合约校验
│   │   │   │   ├── approval_gate.py   # 权限域分离 (write/exec/mcp) 与参数级审批核验
│   │   │   │   ├── mcp_client.py      # MCP 工具白名单加载与受控调用
│   │   │   │   └── skills_loader.py   # Skills 按需发现与动态注入
│   │   │   ├── sandbox/               # 受限 Docker 沙箱
│   │   │   │   └── docker_runner.py   # 无网、降权、资源配额、超时强杀与日志采集
│   │   │   ├── audit/                 # 双源证据图谱与观测
│   │   │   │   ├── invalidation.py    # 写入提交触发旧验证证据 STALE 失效
│   │   │   │   ├── claim_verifier.py  # 静态单元格/规则 + 动态实测回执双源校验
│   │   │   │   └── trace_logger.py    # JSONL Trace 落盘与 SSE 事件总线
│   │   │   └── workers/               # Celery 任务
│   │   │       ├── celery_app.py
│   │   │       ├── ingest_tasks.py    # 幂等文档解析与索引刷新任务
│   │   │       └── sandbox_tasks.py   # 幂等沙箱测试执行任务
│   │   ├── tests/
│   │   │   ├── unit/
│   │   │   ├── integration/           # PG + Redis + Qdrant + Celery + Docker 集成测试
│   │   │   ├── fault_injection/       # 崩溃窗口注入与恢复一致性测试
│   │   │   └── regression/            # 80+ 项核心回归测试集
│   │   ├── Dockerfile
│   │   └── pyproject.toml
│   └── web/                           # Next.js + assistant-ui 前端
│       ├── src/
│       │   ├── app/
│       │   ├── components/
│       │   │   ├── WorkspaceSidebar.tsx
│       │   │   ├── SpecLibraryPanel.tsx
│       │   │   ├── ChatThread.tsx     # assistant-ui 对话流与工具卡片
│       │   │   ├── ApprovalCard.tsx   # 展示 diff/命令/参数哈希的审批卡片
│       │   │   ├── TraceTimeline.tsx  # JSONL Trace + SSE 实时恢复/调用时间线
│       │   │   └── EvidenceAuditDrawer.tsx # Claim-Evidence 双向溯源与人工修订抽屉
│       │   └── lib/sse.ts             # SSE 断线重连客户端
│       ├── Dockerfile
│       └── package.json
├── skills/                            # 内置可按需加载的 Agent Skills
│   ├── python-fastapi-spec/SKILL.md
│   ├── pytest-verification/SKILL.md
│   └── security-compliance/SKILL.md
├── evals/                             # 独立评测套件（与业务代码解耦）
│   ├── datasets/
│   │   ├── spec_to_patch/             # 24+ 个含 PDF 规范与代码仓的端到端任务
│   │   ├── adversarial_traps/         # 缺失条件、规范冲突、过期证据陷阱样本
│   │   └── synthetic_10k_rag/         # 1 万条证据的检索性能压测生成器
│   ├── grader.py                      # 独立判分器（隔离环境运行真实测试与证据校验）
│   ├── perf_bench.py                  # 4 并发缓存命中检索耗时压测脚本
│   └── run_eval.py
├── infra/
│   ├── docker-compose.yml             # api, worker-ingest, worker-sandbox, web, postgres, qdrant, redis
│   └── sandbox-images/
│       └── python-runner.Dockerfile   # 预装 pytest/ruff 等的受限非 root 测试镜像
├── .github/workflows/ci.yml           # Lint + Unit/Regression + Integration + Image Build
└── PROJECT_SPEC.md
```

---

## 5. 核心数据模型与 PostgreSQL Schema（DDL 规范）

所有业务表必须携带 `tenant_id` 实现租户/用户资源隔离，并通过联合索引优化查询与回查性能。

```sql
-- 1. 租户与代码工作区
CREATE TABLE workspaces (
    id                  UUID PRIMARY KEY,
    tenant_id           VARCHAR(64) NOT NULL,
    name                VARCHAR(128) NOT NULL,
    repo_root_path      TEXT NOT NULL,
    current_tree_hash   VARCHAR(64) NOT NULL,  -- 仓库受控文件集合的确定性 SHA256
    allowed_mcp_tools   JSONB NOT NULL DEFAULT '[]',
    bm25_index_version  BIGINT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_workspaces_tenant ON workspaces(tenant_id);

-- 2. 规范文档三级索引：Level 1 文档表
CREATE TABLE spec_documents (
    id                  UUID PRIMARY KEY,
    tenant_id           VARCHAR(64) NOT NULL,
    workspace_id        UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    title               VARCHAR(255) NOT NULL,
    doc_version         VARCHAR(64) NOT NULL,
    file_sha256         VARCHAR(64) NOT NULL,
    storage_uri         TEXT NOT NULL,
    ingest_status       VARCHAR(32) NOT NULL,  -- pending | processing | ready | failed
    idempotency_key     VARCHAR(128) NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, idempotency_key)
);

-- Level 2 证据块/表格单元格表（支持高频候选回查）
CREATE TABLE spec_evidences (
    id                  UUID PRIMARY KEY,
    tenant_id           VARCHAR(64) NOT NULL,
    workspace_id        UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    doc_id              UUID NOT NULL REFERENCES spec_documents(id) ON DELETE CASCADE,
    evidence_type       VARCHAR(32) NOT NULL,  -- text_chunk | table_cell | table_row
    page_number         INT NOT NULL,
    section_path        TEXT,
    table_id            VARCHAR(64),
    row_index           INT,
    col_index           INT,
    raw_content         TEXT NOT NULL,
    metadata_json       JSONB NOT NULL DEFAULT '{}', -- module, api_name, spec_type, unit, etc.
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_spec_evidences_ws_meta ON spec_evidences(workspace_id, doc_id, evidence_type);
CREATE INDEX idx_spec_evidences_meta_gin ON spec_evidences USING GIN (metadata_json);

-- Level 3 结构化约束规则表（用于结构化过滤与兼容性/冲突校验）
CREATE TABLE spec_constraints (
    id                  UUID PRIMARY KEY,
    tenant_id           VARCHAR(64) NOT NULL,
    workspace_id        UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    evidence_id         UUID NOT NULL REFERENCES spec_evidences(id) ON DELETE CASCADE,
    domain              VARCHAR(64) NOT NULL,  -- api_contract | security | error_code | perf_metric | experiment
    subject_key         VARCHAR(128) NOT NULL, -- 如 "POST /v1/orders:amount" 或 "model:llama3:w4a16"
    constraint_type     VARCHAR(64) NOT NULL,  -- type_check | range | enum | forbidden | metric_threshold
    expected_value_json JSONB NOT NULL,        -- {"type": "decimal", "unit": "CNY", "required": true}
    severity            VARCHAR(16) NOT NULL DEFAULT 'must', -- must | should
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_spec_constraints_lookup ON spec_constraints(workspace_id, domain, subject_key);

-- 3. Agent 运行实例与统一 Checkpoint
CREATE TABLE agent_runs (
    id                  UUID PRIMARY KEY,
    tenant_id           VARCHAR(64) NOT NULL,
    workspace_id        UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_query          TEXT NOT NULL,
    task_status         VARCHAR(32) NOT NULL,  -- running | waiting_approval | degraded | completed | failed
    verification_status VARCHAR(32) NOT NULL DEFAULT 'unverified', -- unverified | passed | failed | stale
    budget_config_json  JSONB NOT NULL,
    budget_used_json    JSONB NOT NULL DEFAULT '{}',
    provider_protocol   VARCHAR(32) NOT NULL,  -- responses | chat_completions
    model_name          VARCHAR(128) NOT NULL,
    tool_contract_hash  VARCHAR(64) NOT NULL,  -- 工具 Schema 集合哈希，用于恢复前校验
    trace_file_path     TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_agent_runs_ws ON agent_runs(tenant_id, workspace_id, created_at DESC);

CREATE TABLE agent_checkpoints (
    id                  UUID PRIMARY KEY,
    run_id              UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    step_seq            INT NOT NULL,
    node_name           VARCHAR(64) NOT NULL,
    workspace_tree_hash VARCHAR(64) NOT NULL,
    provider_signature  VARCHAR(128) NOT NULL,
    tool_contract_hash  VARCHAR(64) NOT NULL,
    messages_json       JSONB NOT NULL,        -- 完整交互历史
    graph_state_json    JSONB NOT NULL,        -- LangGraph 状态快照
    pending_calls_json  JSONB NOT NULL,        -- 待执行工具队列
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, step_seq)
);

-- 4. 工具副作用原子收据表
CREATE TABLE tool_receipts (
    id                  UUID PRIMARY KEY,
    run_id              UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    call_id             VARCHAR(128) NOT NULL,
    tool_name           VARCHAR(128) NOT NULL,
    permission_scope    VARCHAR(32) NOT NULL,  -- read_only | file_write | sandbox_exec | mcp_mutate
    param_digest        VARCHAR(64) NOT NULL,  -- Canonical JSON SHA256
    target_path         TEXT,
    pre_content_hash    VARCHAR(64),
    post_content_hash   VARCHAR(64),
    status              VARCHAR(32) NOT NULL,  -- prepared | atomic_replaced | committed | rolled_back | failed
    result_summary_json JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, call_id)
);

-- 5. 参数级细粒度 Web 审批单
CREATE TABLE approval_tickets (
    id                  UUID PRIMARY KEY,
    tenant_id           VARCHAR(64) NOT NULL,
    run_id              UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    call_id             VARCHAR(128) NOT NULL,
    tool_name           VARCHAR(128) NOT NULL,
    permission_scope    VARCHAR(32) NOT NULL,  -- file_write | sandbox_exec | mcp_mutate
    param_digest        VARCHAR(64) NOT NULL,  -- 必须与实际执行参数哈希完全一致
    payload_preview     JSONB NOT NULL,        -- 展示给审批人的 diff 预览或待执行命令
    decision            VARCHAR(32) NOT NULL DEFAULT 'pending', -- pending | approved | rejected | expired
    reviewer_id         VARCHAR(64),
    comment             TEXT,
    decided_at          TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, call_id, param_digest)
);

-- 6. 动态沙箱验证证据表（支持 STALE 失效）
CREATE TABLE verification_evidences (
    id                  UUID PRIMARY KEY,
    run_id              UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    receipt_id          UUID NOT NULL REFERENCES tool_receipts(id),
    workspace_tree_hash VARCHAR(64) NOT NULL,  -- 执行测试时的代码树哈希
    command             TEXT NOT NULL,
    exit_code           INT NOT NULL,
    passed_count        INT DEFAULT 0,
    failed_count        INT DEFAULT 0,
    stdout_snippet      TEXT,
    log_artifact_uri    TEXT NOT NULL,
    is_stale            BOOLEAN NOT NULL DEFAULT FALSE,
    invalidated_by_receipt UUID REFERENCES tool_receipts(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_verify_evidences_run_fresh ON verification_evidences(run_id, is_stale);

-- 7. 最终交付断言与双源 Claim-Evidence 校验表
CREATE TABLE audit_claims (
    id                      UUID PRIMARY KEY,
    run_id                  UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    claim_text              TEXT NOT NULL,
    static_evidence_ids     UUID[] NOT NULL DEFAULT '{}',
    dynamic_evidence_ids    UUID[] NOT NULL DEFAULT '{}',
    verify_status           VARCHAR(32) NOT NULL, -- verified | missing_condition | conflict | stale_evidence | ungrounded
    mismatch_detail_json    JSONB,
    human_revision_history  JSONB NOT NULL DEFAULT '[]', -- 保留人工修订记录
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

---

## 6. 核心子系统详细实现规格

### 6.1 规范感知 RAG 引擎（`app/knowledge/`）

1. **Docling 幂等异步解析（`workers/ingest_tasks.py`）**：
   - 使用 `idempotency_key = sha256(workspace_id + file_sha256 + doc_version)` 保证 Celery 重试不重复建索引。
   - 调用 Docling 提取正文段落与结构化表格，**强制保留 `page_number`、`table_id`、`row_index`、`col_index` 及原始单元格文本**。
   - 同步抽取三级数据：写入 `spec_documents`、`spec_evidences`、`spec_constraints`，将向量写入 Qdrant（Payload 必带 `tenant_id`、`workspace_id`、`evidence_id` 及结构化过滤字段）。
   - 入库完成后原子递增 `workspaces.bm25_index_version`，触发版本化 BM25 缓存更新。

2. **高性能混合检索与缓存策略（`knowledge/retriever.py`）**：
   - **租户隔离**：所有 Qdrant 查询与 PostgreSQL 回查必须强制附加 `tenant_id` 和 `workspace_id` 过滤条件。
   - **版本化 BM25 缓存**：以 `bm25:{workspace_id}:v{bm25_index_version}` 为 Key 缓存在本地进程 LRU + Redis 序列化快照中，避免每次请求全表扫描重建语料；版本号变更时无锁平滑切换。
   - **检索流水线**：
     1. 结构化条件预过滤（`doc_version`、`domain`、`module`、`api_name`、`severity` 等）；
     2. 并行执行 Qdrant Dense Top-K 与版本化 BM25 Top-K；
     3. RRF（Reciprocal Rank Fusion，$k=60$）合并候选 ID；
     4. 通过 PostgreSQL 主键批量候选回查（`WHERE id = ANY(:ids)`）补全正文与元数据；
     5. Cross-Encoder 重排输出最终 Top-N 静态证据，并关联查出对应的 `spec_constraints`。

3. **规范兼容性与前置冲突检查（`knowledge/comparability.py`）**：
   - 在修改代码前，检查检索出的多条 `spec_constraints` 是否存在同一 `subject_key` 下的值冲突（如字段类型、单位、错误码、版本不一致）或必要前提条件缺失。
   - 若检测到缺失或冲突，**不得静默脑补**，必须在状态机中显式标记 `precheck_issues` 并路由至澄清/降级或人工确认节点。

---

### 6.2 宏观编排层（`app/orchestrator/`，LangGraph）

1. **核心状态结构（`SpecForgeState`）**：
   - `run_id`, `tenant_id`, `workspace_id`, `user_query`
   - `intent_type`: `spec_qa | spec_to_patch | compliance_audit | bugfix`
   - `plan_steps`: 结构化子步骤列表
   - `retrieved_evidences`: 静态证据列表（含页码/单元格引用）
   - `extracted_constraints`: 结构化约束列表
   - `precheck_status`: `ok | missing_condition | conflict`
   - `execution_summary`: 自研 Runtime 返回的代码改动摘要与收据 ID 列表
   - `verification_status`: `unverified | passed | failed | stale`
   - `audit_claims`: 双源校验结果列表
   - `budget`: `{max_tokens, used_tokens, max_tool_calls, used_tool_calls, max_retries, deadline_ts}`
   - `degraded_reason`: 失败降级原因（若触发）

2. **有向条件路由图**：
   - `classify_and_plan` → 若为纯规范问答 → `retrieve_spec` → `audit_claims` → `END`
   - 若涉及代码修改 → `retrieve_spec` → `precheck_constraints`
     - `precheck_constraints` 若发现严重冲突且无法自动消解 → `degrade_or_escalate`（显式列出冲突单元格与缺失项）→ `END`
     - 若检索证据不足且未超预算 → 回环到 `retrieve_spec`（改写查询迭代检索）
     - 通过 → `execute_code_runtime`（调用第 6.3 节自研执行内核，内部可能因需要审批而 `interrupt` 挂起）
   - `execute_code_runtime` → `verify_sandbox`（若代码被修改且当前无新鲜通过测试，强制触发沙箱测试审批与执行）
   - `verify_sandbox` → 若测试失败且未超重试预算 → 回环到 `execute_code_runtime` 修复；若超预算 → `degrade_or_escalate`
   - `verify_sandbox` 通过 → `audit_claims`（双源 Claim-Evidence 核验）
     - 若检测到引用了 `stale` 测试证据 → 打回 `verify_sandbox`
     - 若存在无法满足的规范断言 → 显式标记 `conflict / missing_condition` → `END`

3. **预算与失败降级（`orchestrator/budget.py`）**：
   - 每次模型调用和工具调用前检查 Token、工具次数、单步超时、总截止时间与重试上限。
   - 任一预算耗尽时，禁止直接崩溃或返回空响应：切换 `task_status = 'degraded'`，输出当前已提交收据、最新测试状态、未完成原因及可恢复的 `checkpoint_id`。

---

### 6.3 微观可审计执行内核（`app/runtime/`）

1. **双协议模型适配器（`runtime/llm_adapter.py`）**：
   - 统一抽象 `NormalizedModelResponse(text, tool_calls: list[NormalizedToolCall], usage, raw_provider_id)`。
   - 支持两种后端协议切换：
     - **OpenAI Responses API**（处理 `output` items、`function_call`、`call_id`、`function_call_output`）
     - **OpenAI Chat Completions API**（处理 `choices[0].message.tool_calls`、`id`、`role: "tool"`）
   - 所有工具调用统一使用 `call_id` 强关联调用请求、审批单、原子收据与执行结果。

2. **严格参数校验与规范化哈希（`runtime/schema_validator.py`）**：
   - 每次工具执行前，先用 `jsonschema` 按严格模式校验参数（`additionalProperties: false`）。
   - 计算 `param_digest = sha256(canonical_json(params))`（键名递归排序、去除无关空白），用于收据幂等对账与审批绑定。

3. **MCP 白名单与 Skills 按需加载（`mcp_client.py` / `skills_loader.py`）**：
   - **MCP 白名单**：仅允许加载 `workspaces.allowed_mcp_tools` 中显式声明的 MCP Server 与 Tool 名称；每次工具注册后重新计算 `tool_contract_hash = sha256(sorted_tool_schemas)`。
   - **Skills 按需加载**：启动时仅向模型暴露所有可用 Skill 的名称与简短描述（来自 `skills/*/SKILL.md` 的 YAML Frontmatter）；仅当模型调用 `load_skill(skill_name)` 或规划器按仓库特征匹配时，才把完整 `SKILL.md` 正文注入上下文。

4. **文件安全前置条件：完整读取哈希 + 唯一锚点编辑（`runtime/file_ops.py`）**：
   - **防截断丢尾机制**：
     - 运行时在会话态维护 `read_ledger[rel_path] = {full_sha256, is_truncated, line_count}`。
     - 若模型只分页/截断读取了大文件（`is_truncated = True`），**严禁**执行整文件覆写；对于局部修改，也必须先持有当前文件的**完整读取哈希**（可通过 `read_file` 完整读取或分块读满全文件后由服务端聚合计算确认）方可写入。
   - **唯一锚点编辑（Unique Anchor Edit）**：
     - 编辑工具 `edit_file(path, expected_file_sha256, old_anchor, new_content)` 必须满足：
       1. `path` 经 `realpath` 解析后严格位于 `workspace.repo_root_path` 内部（防路径穿越）；
       2. 磁盘当前文件的 SHA256 必须等于 `expected_file_sha256`（防并发/脏写）；
       3. `old_anchor` 在目标文件中**必须恰好出现 1 次**（出现 0 次返回 `ANCHOR_NOT_FOUND`，出现 ≥2 次返回 `ANCHOR_NOT_UNIQUE`）。

5. **原子收据流程与崩溃窗口处理（`runtime/receipt_store.py`）**：
   - 任何产生文件写入副作用的调用，严格执行三阶段协议：
     1. **`prepared`**：校验审批票据有效后，在 PostgreSQL 写入 `tool_receipts(status='prepared', param_digest, pre_content_hash)`；同时将新内容写入同目录临时文件 `.specforge.tmp.<call_id>` 并执行 `fsync()`。
     2. **`atomic_replaced`**：调用 `os.replace(tmp_path, target_path)` 实现 POSIX 原子替换，并对父目录 `fsync()`，更新收据 `status='atomic_replaced', post_content_hash=<new_sha256>`。
     3. **`committed`**：重算 `workspaces.current_tree_hash`，触发第 6.5 节的**验证态失效钩子**，在单事务内更新 `tool_receipts.status='committed'` 并写入新 Checkpoint。
   - **崩溃窗口对账算法（Recovery Reconciliation）**：
     - 恢复时扫描所有非 `committed` 的 `tool_receipts`：
       - 若收据为 `prepared`：计算磁盘目标文件当前哈希 `disk_hash`：
         - 若 `disk_hash == pre_content_hash`：说明崩溃发生在原子替换前 → 清理残余 `.tmp` 文件，可安全重执行或退回队列。
         - 若 `disk_hash == post_content_hash`（或匹配预期写入结果）：说明替换已生效但状态未落库 → 推进状态至 `committed` 并触发失效钩子，**绝不重复执行**。
         - 否则：说明外部修改破坏了工作区 → 阻断自动恢复并报 `WORKSPACE_DIVERGED` 错误。
       - 若收据为 `atomic_replaced`：直接补齐 `current_tree_hash` 更新、失效钩子与 `committed` 落库。

6. **Checkpoint 持久化与恢复前合约校验（`runtime/checkpoint.py`）**：
   - 每次模型回复、审批挂起、工具 `committed` 后写入 `agent_checkpoints`。
   - 调用 `POST /api/runs/{run_id}/resume` 恢复前，**必须依次校验三项合约**：
     1. 当前磁盘 `workspace_tree_hash` 与最新 Checkpoint 一致（除非已完成上述崩溃收据对账）；
     2. `provider_signature`（协议 + 模型名）与 Run 创建时一致（或显式允许迁移标志）；
     3. `tool_contract_hash` 一致（防止 MCP 工具 Schema 变更导致旧待执行队列参数错位）。
   - 任一校验失败则拒绝盲目恢复，返回精确差异诊断信息。

---

### 6.4 细粒度权限审批与受限 Docker 沙箱

1. **权限域严格分离（`runtime/approval_gate.py`）**：
   - `read_only`（检索文档、读文件、grep、列目录）：默认自动放行。
   - `file_write`（编辑/创建/删除文件）：必须有匹配的 `approval_tickets(scope='file_write', decision='approved')`。
   - `sandbox_exec`（运行测试/脚本命令）：必须有独立的 `approval_tickets(scope='sandbox_exec', decision='approved')`；**批准写文件绝不等于批准执行测试**。
   - `mcp_mutate`（有副作用的外部 MCP 工具）：必须独立审批。
   - **强绑定校验**：执行工具前，系统重新计算 `(run_id, call_id, canonical_param_hash, permission_scope)`，必须与已批准审批单完全一致；若模型重试生成了新参数，必须发起新审批单。

2. **受限 Docker 沙箱测试执行器（`sandbox/docker_runner.py` + `workers/sandbox_tasks.py`）**：
   - 由 Celery `sandbox_exec` 队列异步执行，支持超时强杀与幂等结果回写。
   - 容器启动强制安全参数：
     - `network_mode="none"`（完全断网）
     - `user="1000:1000"`（非 root 运行）
     - `cap_drop=["ALL"]`, `security_opt=["no-new-privileges:true"]`
     - `read_only=True`（根文件系统只读，仅 `/tmp` 挂载小容量 `tmpfs`，代码仓以快照副本挂载供测试运行，防止测试脚本篡改宿主机真实仓库）
     - 资源配额：`mem_limit="1g"`, `nano_cpus=1_000_000_000`, `pids_limit=128`, 硬超时 `timeout=120s`
   - 解析测试输出（如 Pytest JUnit XML / JSON report），生成 `verification_evidences` 记录并落盘完整日志。

---

### 6.5 双源证据图谱、验证态失效与 Claim-Evidence 校验（`app/audit/`）

1. **验证态自动失效（`audit/invalidation.py`）**：
   - 在 `tool_receipts` 的任意 `file_write` 操作进入 `committed` 的同一数据库事务中执行：
     ```sql
     UPDATE verification_evidences
     SET is_stale = TRUE, invalidated_by_receipt = :receipt_id
     WHERE run_id = :run_id AND is_stale = FALSE;

     UPDATE agent_runs
     SET verification_status = 'stale', updated_at = NOW()
     WHERE id = :run_id;
     ```
   - 同时通过 SSE 广播 `evidence.invalidated` 事件，前端立刻将旧测试徽标变为“已失效（代码已变更）”。

2. **双源 Claim-Evidence 校验器（`audit/claim_verifier.py`）**：
   - 将最终交付报告拆解为结构化断言列表 `AuditClaim[]`，逐条核验：
     - **静态规范维度**：断言中引用的字段名、数据类型、接口路径、错误码、单位、指标阈值，必须与所关联 `spec_evidences`（原始表格单元格/段落）及 `spec_constraints` 精确一致；若规范条件缺失或存在多文档冲突，标记为 `missing_condition` 或 `conflict`。
     - **动态实测维度**：任何声称“已修复 / 已通过测试 / 符合规范”的断言，必须关联至少一条 `is_stale = FALSE`、`exit_code = 0` 且 `workspace_tree_hash == workspaces.current_tree_hash` 的 `verification_evidences`；否则标记为 `stale_evidence` 或 `ungrounded`，阻止输出“全部通过”结论。
   - **人工修订留痕**：提供接口允许审核人修订某条断言状态或补充说明，追加写入 `audit_claims.human_revision_history`（含操作人、时间戳、原值、新值）。

---

## 7. API 接口与 SSE 事件协议规范

### 7.1 核心 REST API
- **工作区**：
  - `POST /api/workspaces` / `GET /api/workspaces/{id}`
- **规范文档库**：
  - `POST /api/workspaces/{id}/documents`（上传 PDF/DOCX/MD，触发 Celery 幂等入库）
  - `GET /api/workspaces/{id}/documents/{doc_id}/status`
  - `POST /api/workspaces/{id}/search`（调试/直查混合检索，支持结构化过滤条件）
- **Agent 运行与恢复**：
  - `POST /api/workspaces/{id}/runs`（发起新任务，可选 `provider_protocol: responses | chat_completions`）
  - `GET /api/runs/{run_id}/events`（SSE 流式端点，支持 `Last-Event-ID` 断线续传）
  - `POST /api/runs/{run_id}/resume`（触发崩溃对账 + 合约校验 + Checkpoint 恢复）
- **细粒度审批**：
  - `GET /api/runs/{run_id}/approvals`
  - `POST /api/approvals/{ticket_id}/decision`（提交 `approved | rejected` 与审批备注，唤醒挂起的 Run）
- **审计报告与观测**：
  - `GET /api/runs/{run_id}/audit`（返回完整双源 Claim-Evidence 报告、静态单元格引用、动态测试回执与失效历史）
  - `PATCH /api/audit-claims/{claim_id}/revision`（人工修订审计条目并留痕）
  - `GET /api/runs/{run_id}/trace`（读取结构化 JSONL Trace）

### 7.2 SSE 事件标准格式（同时写入 JSONL Trace）
每条事件均包含：`event_id`, `run_id`, `seq`, `ts`, `type`, `payload`：
- `run.started` / `node.transition` / `token.delta`
- `rag.retrieved`（返回召回证据数、缓存命中状态、耗时、过滤条件）
- `precheck.flagged`（规范冲突或缺失条件告警）
- `tool.proposed`（`call_id`, `tool_name`, `param_digest`, `permission_scope`）
- `approval.required` / `approval.resolved`
- `tool.receipt`（`call_id`, `status: prepared|atomic_replaced|committed`, `pre_hash`, `post_hash`）
- `evidence.invalidated`（代码写入导致旧测试证据失效）
- `sandbox.completed`（`exit_code`, `passed_count`, `failed_count`, `workspace_tree_hash`）
- `audit.completed`（各类 Claim 校验统计与报告链接）
- `run.recovered` / `run.degraded` / `run.completed` / `run.error`

---

## 8. 前端工作台设计（`apps/web/`，Next.js + assistant-ui）

采用**三栏工程化工作台布局**：
1. **左栏（工作区与规范库）**：
   - 切换 Workspace、上传规范 PDF/表格文档并实时查看 Celery 入库进度、查看历史 Run 列表与任务态/验证态双重徽标。
2. **中栏（`assistant-ui` 主交互流）**：
   - 实时渲染 SSE 流式思考与回复；
   - **结构化工具卡片**：展示工具名、`call_id`、收据状态（`prepared → committed`）；
   - **参数级审批卡片（`ApprovalCard`）**：区分 `文件写入` 与 `沙箱执行` 两种视觉样式，直观展示 Unified Diff 或完整待执行命令以及 `param_digest`，提供批准/拒绝按钮。
3. **右栏（观测与双源审计抽屉，双 Tab 切换）**：
   - **Tab 1 — Trace 时间线**：展示节点流转、RAG 耗时、工具调用、审批决策、崩溃恢复与预算消耗进度条。
   - **Tab 2 — 证据审计面板（`EvidenceAuditDrawer`）**：逐条列出 `AuditClaim` 及其校验标签（已验证 / 缺失条件 / 规范冲突 / 测试已失效）；点击任意断言可展开对应的**静态规范原页码+表格单元格**与**最新 Docker 测试回执日志**，并支持人工修订记录。

---

## 9. 评测体系、性能压测与 CI 验收标准

### 9.1 四层自动化验证
1. **单元测试与回归测试集（`apps/api/tests/`，目标 ≥ 90 项）**：
   - 覆盖锚点唯一性、截断读取拦截、路径穿越拦截、双协议解析、参数哈希审批篡改拦截、验证态 STALE 失效、Claim-Evidence 冲突检测、RRF/BM25 版本缓存切换、多租户隔离。
2. **崩溃窗口故障注入测试（`tests/fault_injection/`）**：
   - 通过可注入 Fault Hook 模拟 4 类崩溃点：① 写入 `prepared` 后崩溃；② `os.replace` 后更新数据库前崩溃；③ 审批通过后执行前崩溃；④ Docker 沙箱执行中途 Worker 被杀。
   - **硬验收指标**：恢复后 `0 重复副作用`、`0 文件损坏截断`、合约变更时 `100% 阻断盲目恢复`。
3. **检索与缓存性能基准（`evals/perf_bench.py`）**：
   - 生成 10,000 条合成规范与表格证据入库，对比冷启动/无缓存 vs 版本化 BM25 缓存 + 候选回查 + 索引优化在 **4 并发缓存命中**场景下的 P50/P95 延迟（目标：优化后 4 并发缓存命中延迟 `< 0.3s`）。
4. **独立端到端评测集（`evals/run_eval.py` + `evals/grader.py`）**：
   - **Spec-to-Patch 任务集（24 个独立任务，覆盖 8 类场景）**：字段新增/类型修改、错误码对齐、参数校验规则补齐、兼容旧版字段、安全规范修复、单测补全等。在固定模型配置下支持重复跑测，输出通过率与单任务中位耗时。
   - **对抗陷阱集（10 个 Trap Cases）**：故意构造规范缺条件、多文档字段冲突、强制注入旧测试证据不重跑等，验证**冲突/缺失检出率**与**Stale 证据阻断率 = 100%**。

### 9.2 CI 流水线（`.github/workflows/ci.yml`）
- 每次 PR / Push 自动执行：
  1. `ruff` + `mypy` + 前端 `tsc --noEmit`；
  2. 单元测试与回归测试；
  3. 启动 PostgreSQL + Redis + Qdrant 服务容器运行数据库与 Celery 队列集成测试；
  4. 构建 `api`、`web`、`sandbox-python-runner` Docker 镜像验证。

---

## 10. 给 AI 实施助手的分阶段开发计划（Milestone Plan）

> **执行规则**：请严格按 M1 → M6 顺序推进。每个 Milestone 完成后，必须运行对应验证命令并向用户汇报实测结果，不得跳过测试进入下一阶段。

- **M1：基础设施、统一 Schema 与多租户骨架**
  - **交付物**：`infra/docker-compose.yml`、FastAPI 骨架、第 5 节完整 PostgreSQL ORM + Alembic 迁移脚本、租户隔离中间件、健康检查端点。
  - **验收标准**：`docker compose up` 一键拉起 PG/Redis/Qdrant/API/Worker；Alembic 迁移与基础 CRUD 集成测试全绿。

- **M2：规范感知 RAG 引擎与性能优化**
  - **交付物**：Docling 解析器（保留页码与表格单元格坐标）、Celery 幂等入库任务、Qdrant + 版本化 BM25 缓存 + RRF + Cross-Encoder 检索器、结构化过滤、`comparability.py` 冲突检查器、`evals/perf_bench.py`。
  - **验收标准**：上传含复杂表格的测试 PDF 后能准确召回指定单元格并过滤结构化条件；1 万条合成数据 4 并发缓存命中压测脚本跑通并输出前后耗时对比。

- **M3：可审计执行内核（Forge Runtime）与受限 Docker 沙箱**
  - **交付物**：双协议 LLM 适配器、JSON Schema 校验器、`file_ops.py`（完整读取哈希 + 唯一锚点）、`receipt_store.py`（三阶段原子收据与崩溃对账）、`checkpoint.py`（合约校验）、`approval_gate.py`（权限域分离与参数绑定）、MCP 白名单与 `skills/` 按需加载、`docker_runner.py` + Celery 沙箱任务。
  - **验收标准**：通过全部安全单测（截断拦截、锚点冲突、审批参数篡改拦截、沙箱断网/只读验证）及 4 类崩溃窗口故障注入测试。

- **M4：LangGraph 宏观编排、双源证据校验与失效闭环**
  - **交付物**：`orchestrator/graph.py` 完整状态机、Budget 控制器与失败降级、`invalidation.py` 写入自动置旧验证证据 `STALE`、`claim_verifier.py` 双源校验器、JSONL Trace + SSE 断线重连事件流、全部第 7 节 REST/SSE API。
  - **验收标准**：使用端到端集成测试验证完整链路：“上传规范 PDF → 修改代码 → 审批写入 → 沙箱跑测通过 → 二次修改代码触发 `STALE` → 重新跑测 → 生成双源可溯源审计报告”。

- **M5：Next.js + assistant-ui 前端工作台**
  - **交付物**：三栏交互界面（工作区与文档库、`assistant-ui` 流式对话与 `ApprovalCard`、右栏 `TraceTimeline` 与 `EvidenceAuditDrawer` 含人工修订提交）。
  - **验收标准**：前端 `npm run build` 零报错；浏览器端完整走通上传文档 → 发起任务 → 审批文件修改 → 审批沙箱测试 → 点击审计结论溯源到页码单元格与最新测试日志。

- **M6：独立评测集、回归测试补齐与 CI 流水线**
  - **交付物**：`evals/datasets/`（24 个 Spec-to-Patch 任务 + 10 个对抗陷阱样本）、`evals/grader.py`、`evals/run_eval.py`、≥ 90 项回归测试、`.github/workflows/ci.yml` 及完整 `README.md`。
  - **验收标准**：CI 全流程通过；输出一份可直接用于简历的真实评测汇总报告（包含检索延迟优化数据、端到端通过率、中位耗时、陷阱拦截率、故障恢复一致性数据）。
