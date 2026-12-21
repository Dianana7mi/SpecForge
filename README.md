# SpecForge

规范驱动的可审计研发 Agent 平台。[项目规格](PROJECT_SPEC.md)列出了 M1–M6 的交付和验收条件。

项目已实现规范检索、规范前置校验、参数级审批、受控文件修改、Docker 验证、审批续跑、证据审计和三栏工作台。各阶段的实测结果与待验收项见[验收记录](VERIFICATION.md)。

## 启动和验收

需要 Docker Desktop 的 Linux 容器引擎和 PowerShell 7。从本目录执行：

```powershell
Set-Location infra
./init-env.ps1
docker compose up --build --wait
docker compose --profile test run --build --rm integration
```

`init-env.ps1` 只需运行一次。它在 `infra/.env` 生成 PostgreSQL 密码和 JWT 签名密钥。首次启动会下载镜像。迁移容器应用 Alembic 版本后，API 与 Worker 才开始工作。

- API 文档：<http://127.0.0.1:8010/docs>
- 工作台：<http://127.0.0.1:13010>
- 进程检查：<http://127.0.0.1:8010/health/live>
- 依赖检查：<http://127.0.0.1:8010/health/ready>

在 `infra` 中签发两小时有效的本地测试凭据，然后创建工作区：

```powershell
$token = docker compose exec -T api python -m app.auth demo alice
$headers = @{ Authorization = "Bearer $token" }
$base = 'http://127.0.0.1:8010/api/workspaces'
$workspace = Invoke-RestMethod $base -Method Post -Headers $headers -ContentType 'application/json' -Body '{"name":"API 契约演示"}'
Invoke-RestMethod "$base/$($workspace.id)" -Headers $headers
```

凭据由部署操作者签发。租户取自经验证的 JWT，工作区目录由服务端在受管存储卷中分配。对其他租户的工作区查询返回 404。基础设施服务留在 Compose 网络内，API 仅绑定本地回环地址。

运行代码任务前，在 `infra/.env` 配置 `SF_MODEL_API_KEY`、`SF_MODEL_BASE_URL` 和 `SF_MODEL_NAME`，然后运行 `docker compose up -d api worker-ingest worker-sandbox` 让容器应用配置。工作台的协议选择须与模型提供方匹配。纯规范检索和证据浏览可以独立使用。

将代码复制到工作区后再开始运行。以下是在 `infra` 中，为上述 `demo` 租户导入随项目附带的示例代码：

```powershell
$workspacePath = "/var/lib/specforge/workspaces/demo/$($workspace.id)"
$container = docker compose ps -q api
$repo = (Resolve-Path -LiteralPath '../examples/currency/repository').Path
docker cp "$repo/." "${container}:$workspacePath"
docker compose exec -T -u root api chown -R specforge:specforge "$workspacePath"
```

在工作台连接令牌，选择工作区，上传示例 [`currency-spec.pdf`](examples/currency/currency-spec.pdf)。等文档状态为“已入库”，选择“按规范改代码”，提交「按 PDF 的 `currency` 条款修改 `contract_app.py`，保留现有测试并运行 Python 测试」。检查并分别批准文件变更和沙箱测试。测试完成后打开“证据审计”，查看原文页码、表格行列、Docker 测试日志和人工复核记录。

Python 沙箱镜像随 Compose 启动。要运行 Vitest 或 Jest，执行 `docker compose --profile node build sandbox-node`，然后用 `docker compose --profile test run --build --rm -e SF_RUN_NODE=1 integration` 验证。沙箱运行时断网，工程依赖应由部署者预置在对应的可信镜像中。Docker Socket 仅挂载在沙箱 Worker 和集成验证容器上，Linux 部署可使用 `SF_DOCKER_GID` 匹配本机 Socket 的组。沙箱 Worker 属于可信部署组件，单独运行接收不可信代码的业务时应使用专用 Docker 主机。

本地快速验证可在 `apps/api` 执行：

```powershell
uv sync --locked --extra rag --extra dev --python 3.12
uv run --locked --extra rag --extra dev ruff check
uv run --locked --extra rag --extra dev mypy
uv run --locked --extra rag --extra dev pytest -q
```

本地运行默认跳过需要真实服务的集成测试。Compose 集成测试验证 Alembic 表结构、真实 HTTP 创建和读取、跨租户请求与跨租户外键写入拒绝，以及 Redis Broker 上两条队列的真实 Worker 消费。

## 规范文档

工作区接口创建成功后，用同一个 Bearer Token 向 `/api/workspaces/{id}/documents` 发送 multipart 请求，字段名为 `file` 和可选的 `doc_version`。支持 PDF、DOCX 和 Markdown。通过返回的文档 ID 查询入库状态，状态达到 `ready` 后即可向 `/api/workspaces/{id}/search` 提交检索请求。

PDF 入库使用文档文本层和表格布局。纯图像扫描件需要先添加 OCR 文本层。

```json
{
  "query": "order_amount decimal currency",
  "filters": {"doc_version": "2026.1", "api_name": "/v1/orders"},
  "top_n": 8
}
```

规则表可使用 `domain`、`subject_key`、`constraint_type`、`expected_value_json` 列，辅以 `api_name`、`module` 和 `severity`。例如某条金额字段规则的 `expected_value_json` 可以填写 `{"type":"decimal","unit":"CNY"}`。含有完整规则标识但未给出有效 JSON 值的行会报告缺失条件。其他文档正文和表格可作为检索证据。PDF 证据附带页码和表格坐标，页码不可用时返回 0。

Docling、Dense 和 Cross-Encoder 首次运行会下载 CPU 模型。可以用 `infra/host-validation.yml` 将数据库、Redis 和 Qdrant 仅映射到本机回环地址，再用 `host-validation.ps1` 为 Windows API 和 Celery `--pool=solo` 进程配置连接。本地 Worker 和容器 Worker 应分别使用各自的测试环境，验证同一队列时只保留与当前代码版本匹配的消费者。

### Windows 本机验证

此方式只在 Docker 中启动数据服务和测试沙箱，Python 与 Next.js 从宿主机运行。先在 `infra` 执行以下命令，首次运行前生成 `.env`。

```powershell
docker compose stop worker-ingest worker-sandbox
docker compose -f docker-compose.yml -f host-validation.yml up -d --wait postgres redis qdrant
docker compose build sandbox-python
```

在 `apps/api` 执行 `uv sync --locked --extra rag --extra dev --python 3.12`。在运行 API 与两个 Worker 的每个终端先执行 `. ../../infra/host-validation.ps1`，再分别运行以下三组命令。

```powershell
uv run --no-sync alembic upgrade head
uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port 8011
```

```powershell
uv run --no-sync celery -A app.workers.celery_app:celery worker --pool=solo -Q doc_ingest -n local-ingest@%h -l INFO
```

```powershell
uv run --no-sync celery -A app.workers.celery_app:celery worker --pool=solo -Q sandbox_exec -n local-sandbox@%h -l INFO
```

在 `apps/api` 加载同一配置后可用 `uv run --no-sync python -m app.auth demo alice` 签发验证凭据。工作台指向 API 的 `8011` 端口，样例代码复制到 `$env:SF_WORKSPACE_DIR/demo/<工作区 ID>`。

在配置好真实服务的 `apps/api` 环境下运行检索基准：

```powershell
uv run --locked --extra rag python ../../evals/perf_bench.py
```

基准固定 10,000 条合成证据和 4 个并发请求，对比重建 BM25 索引与命中版本化缓存两条路径，输出 P50、P95 和命中次数。

## 工作台验证

在 `apps/web` 使用 Node.js 22 或更新版本运行 `npm ci`、`npm run build` 和 `npm run typecheck`。本地验证可在能启动 Next.js 的终端中指定验证 API：

```powershell
$env:SF_BACKEND_URL = 'http://127.0.0.1:8011'
npm run start -- --hostname 127.0.0.1 --port 13010
```

浏览器验收脚本为 `apps/web/tests/workbench.spec.ts`。执行 `npm run test:e2e` 时提供 `SF_E2E_WEB_URL`、`SF_UI_TENANT`、该租户的 `SF_UI_TOKEN`、API 进程的 `SF_UI_WORKSPACES` 路径，以及包含 `currency` 规范条款的本地 PDF 路径 `SF_UI_PDF`。测试会为该租户新建工作区、写入配套的合成代码、上传 PDF、点击两种审批、展开原文单元格与测试日志，最后提交人工修订。Python 测试文件 `tests/integration/test_spec_to_patch_live.py` 中的 `contract` 函数可以生成配套 PDF。

## 独立评测

用配置了真实模型的验证栈运行。评测进程必须能连到同一 PostgreSQL 并读写同一受管工作区目录。评测会创建独立合成工作区，自动批准预定义的测试操作，并消耗配置模型的额度。

```powershell
Set-Location apps/api
. ../../infra/host-validation.ps1
uv run --locked --extra rag --extra dev python ../../evals/run_eval.py `
  --api-url http://127.0.0.1:8011 --protocol chat_completions `
  --output ../../evals/results/my-run.json
```

`--suite patch` 或 `--suite traps` 可单独选择任务集，`--case` 可重复指定任务，`--repeat` 可对同一模型配置重复评测。代码任务通过真实 API 跑完双审批与审计，随后将变更复制到独立沙箱，用 Agent 未接触的测试检查最终行为。对抗样本检查缺失和冲突是否提前阻断，以及代码树变化后证据是否过期。

规范解析与检索实现参考了同工作区的 PaperMind，许可见 [PAPERMIND-LICENSE](PAPERMIND-LICENSE)。
