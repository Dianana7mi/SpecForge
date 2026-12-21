# SpecForge 验收记录

## M1 · 基础设施和租户隔离

2026-12-02 在本机 Docker Desktop Linux 引擎上验证。PostgreSQL 16、Redis、Qdrant、迁移容器、API 和两个 Celery Worker 均启动成功。

| 检查 | 实测结果 |
| --- | --- |
| Compose 启动与可用性 | API readiness 返回 PostgreSQL、Redis、Qdrant 均为 `ok` |
| Alembic | `upgrade head` 退出码 0，`alembic check` 无待生成操作 |
| Compose 测试容器 | 12 通过，包括真实 HTTP 工作区读写、跨租户外键写入拒绝、两条 Celery 队列的 Redis 投递与消费 |
| M1 静态检查 | Ruff、mypy 通过 |

该测试结果针对 M1 版本，涵盖基础设施与租户边界。后续阶段按照各自的验收条件单独记录。

## M2 · 规范解析和检索

Windows 上的 API 和 Celery Worker 使用 C 盘已有模型文件，并连接 Compose 中的 PostgreSQL、Redis 和 Qdrant。17 项测试通过。真实 Docling PDF 流程确认了表格单元格的页码与列号、对应规则的 CNY 单位、文档版本过滤和重复上传幂等性。

额外使用同一条规则生成 Markdown 和 DOCX 文档，两种格式都解析出零基坐标 `row=1, col=1` 的 `currency` 单元格和 `CNY` 约束。

10,000 条合成证据的混合检索，4 并发，每条路径 16 次采样。

| 路径 | P50 | P95 | BM25 缓存命中 |
| --- | ---: | ---: | ---: |
| 每次重建词法索引 | 2126.20 ms | 2292.48 ms | 0/16 |
| 版本化缓存 | 196.28 ms | 229.95 ms | 16/16 |

前两轮的热路径 P95 为 316.04 ms 和 312.08 ms。最终测量在暂停空闲验证进程后执行，包含查询向量缓存和相同文本重排去重。数值只适用于本机、指定语料与重复查询的缓存命中条件。[最终数据](evals/perf-local.json)、[首轮](evals/perf-local-initial.json)、[第二轮](evals/perf-local-dedup.json)。

## M3 · 执行内核和沙箱

真实 PostgreSQL、MCP stdio、Celery Worker 和 Docker Python Runner 验证通过 23 项。Windows 符号链接创建权限不足，1 项跳过。执行窗口分别覆盖审批后执行前、prepared 后、文件原子替换后和 Docker 测试启动后。恢复用例断言写入内容及 mtime 不重复变化，沙箱证据只有一条，同时断言断网、非 root 与只读根文件系统及工作区。单独校验 Provider、工具合约与磁盘树三类不匹配。

## M4 · LangGraph 和双源审计

使用 `deepseek-flash` 的真实 Chat Completions 调用，在 Windows API 环境配合真实 PostgreSQL、Redis、Qdrant、Celery 和 Docker 验证。一次 PDF 到代码的端到端测试包含两次代码变更，两次分别审批文件写入和 Docker 测试。第二次变更在新测试完成前自动失效第一次测试证据，审计结果随之更新。报告链接可读取静态 PDF 来源与动态日志，SSE 能从指定事件 ID 续传。

## M5 · 工作台

Next.js 16.4.6 生产构建和 TypeScript 类型检查通过。Playwright 在 Chromium 内核的 Microsoft Edge 中运行生产构建，使用真实 API、模型、队列和沙箱。最终用例通过，业务场景耗时 **27.7 秒**，整次浏览器测试耗时 **31.5 秒**。

用例覆盖 PDF 上传入库、代码任务、分别批准文件修改和容器测试、完成状态、原文第 1 页对应表格单元格、完整 Pytest 日志和人工修订。生产 standalone 产物也通过同一用例，业务场景耗时 30.5 秒。浏览器未报告页面异常。[工作台截图](docs/workbench.png)。

## M6 · 评测和 CI

后端全量回归 **94 项通过，1 项跳过**，用时 67.84 秒。这次运行启用了真实模型和 PostgreSQL、Redis、Qdrant、Celery、MCP、Docker Python 与 Node Runner。Windows 当前账户无法创建测试用符号链接，该项按条件跳过。同一符号链接越界场景在 Linux Docker 中用当前源码单独验证通过。Ruff、Ruff format 和 mypy 均通过。

使用 `deepseek-flash` 和 Chat Completions 协议运行 24 个合成代码任务和 10 个对抗样本。代码任务的计时从发起 Agent 运行到取得终态，包含审批和 Docker 执行，PDF 入库与独立判分另外执行。独立判分器检查工作区操作范围，在另一份 Docker 快照中运行 Agent 未见过的测试。

| 验收项 | 实测 |
| --- | ---: |
| Spec-to-Patch 通过率 | 24/24（100%） |
| 代码任务中位耗时 | 18.37 秒 |
| 缺失条件拦截 | 4/4 |
| 规范冲突拦截 | 3/3 |
| 旧测试证据拦截 | 3/3 |
| 对抗样本中位耗时 | 19.66 秒 |
| Vitest 和 Jest 容器测试 | 各通过 1 个真实测试 |

`stable-dedup` 首次评测检查了代码变更，单独复跑时增加了对新回归测试的要求。增强样本通过，且新测试在原始代码上失败。汇总采用该增强结果，同时保留首轮记录。[逐任务评测](evals/results/live-deepseek-flash.json)、[增强样本](evals/results/live-deepseek-regression-complement.json)、[示例执行记录](docs/evaluation-trace.ndjson)。

这些指标来自本机、固定模型和合成题集。恢复指标来自 4 个注入窗口，记录到 0 次重复文件替换、0 次文件截断和 0 条重复沙箱证据。沙箱中断通过容器启动后注入异常测试，随后由真实 Celery 接续。工作区、模型标识和工具合约三类不匹配均阻断恢复。

额外运行了真实模型写入审批拒绝用例。拒绝后任务降级，代码树哈希一致，已提交回执 0 条，审计没有放行。[拒绝记录](evals/results/approval-denied.json)。

## 验证环境与边界

- 本机端到端采用 Windows Python 和 Next.js，配合 Docker 中的 PostgreSQL、Redis、Qdrant 和隔离的测试容器。Alembic `check` 与 Compose 配置解析通过。
- 最终版本的全栈 Compose 冷构建遇到 Python 包下载超时和 npm `ECONNRESET`。降低下载并发、复用缓存后再次尝试，Docker 所在 C 盘剩约 1.7 GiB 时暂停构建。全容器冷启动的验收仍待完成。
- OpenAI Responses 适配经过协议解析与回传测试。真实模型验收使用 DeepSeek Chat Completions。
- GitHub Actions 工作流已随源码交付，远端运行待触发。

## 项目经历摘要

实现基于 LangGraph 与自研工具执行内核的规范驱动 Coding Agent，打通结构化文档检索、参数绑定双审批、Docker 隔离跑测和双源证据审计。用原子回执、工作区哈希和故障注入验证崩溃恢复与旧证据拦截。在固定合成任务集上获得 24/24 端到端通过、10/10 陷阱拦截，单任务中位耗时 18.37 秒。10,000 条证据、4 并发的缓存命中路径将检索 P95 从 2292.48 ms 降到 229.95 ms。
