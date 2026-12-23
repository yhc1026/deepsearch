# DeepSearch Agents

## 环境要求

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- Docker & Docker Compose
- Node.js & [pnpm](https://pnpm.io/)
- 大模型 API Key（OpenAI 兼容接口）
- Tavily API Key

## 快速开始

### 1. 安装依赖

```bash
uv sync
```

### 2. 配置环境变量

```bash
cp .env.example .env
```

编辑 `.env`，填入你的 API Key 和服务地址：

```bash
# LLM
MODEL=qwen-max
API_KEY=你的API_KEY
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1

# Tavily 搜索
TAVILY_API_KEY=你的TAVILY_API_KEY

# MySQL（docker compose up -d 后可用，宿主机端口 3307 避开 OJ 的 3306）
MYSQL_USER=root
MYSQL_PASSWORD=root
MYSQL_DATABASE=deepsearch_db
MYSQL_HOST=localhost
MYSQL_PORT=3307
```

### 3. 启动基础设施

```bash
# MySQL（业务数据库）+ ChromaDB（向量库 server 模式）
cd docker && docker compose up -d
```

### 4. 启动后端服务

```bash
# 生产模式
uv run python start_services.py

# 开发模式（热重载）
uv run python start_services.py --reload
```

启动后各服务监听端口：

| 端口 | 服务 | 模块路径 |
|------|------|---------|
| 8000 | 主智能体（Orchestrator） | `agents.orchestrator.server:app` |
| 8001 | 网络搜索 Agent | `agents.network_search.server:app` |
| 8100 | MySQL MCP Server | `agents.database_query.mcp_server:http_app` |
| 8002 | 数据库查询 Agent | `agents.database_query.server:app` |
| 8004 | 向量检索 Agent | `agents.vector_search.server:app` |
| 8005 | 长期记忆 Agent | `agents.memory_agent.server:app` |
| 8006 | 文档撰写 Agent | `agents.document_writer.server:app` |
| — | 异步摘要 Agent（后台循环，无 HTTP） | `python -m agents.backend.summary_agent.server` |

健康检查：`curl http://localhost:800{0,1,2,4,5,6}/health`

### 5. 启动前端

```bash
cd frontend
pnpm install
pnpm dev
```

## API 接口

主服务 (port 8000)：

| 接口 | 说明 |
|------|------|
| `GET /health` | 健康检查 |
| `POST /api/task` | 提交搜索任务 |
| `POST /api/task/{thread_id}/cancel` | 取消任务 |
| `POST /api/upload` | 上传附件 |
| `GET /api/files?path=...` | 列出输出文件 |
| `GET /api/download?path=...` | 下载文件 |
| `GET /api/sessions` | 历史会话列表 |
| `GET /api/sessions/{thread_id}/conversations` | 会话对话记录 |
| `POST /api/auth/register` / `POST /api/auth/login` | 注册 / 登录（教学级鉴权） |
| `WebSocket /ws/{thread_id}` | 实时推送执行进度 |

## 项目结构

```
deepsearch/
├── agents/
│   ├── orchestrator/           # 主智能体（planner + executor + API server + A2A 客户端）
│   ├── network_search/         # 网络搜索 Agent（Tavily）
│   ├── database_query/         # 数据库查询 Agent（MySQL + MCP server/client）
│   ├── vector_search/          # 向量检索 Agent（ChromaDB 混合检索 + rerank）
│   ├── memory_agent/           # 长期记忆 Agent（复用 vector_store）
│   ├── document_writer/        # 文档撰写 Agent（Markdown / PDF）
│   └── backend/
│       └── summary_agent/      # 异步摘要 Agent（24h 循环，无 HTTP）
├── shared/                     # 公共基础库（llm / logger / monitor / A2A 基类）
├── docker/                     # 宿主机中间件 compose（MySQL + ChromaDB）
├── deploy/                     # 容器化部署（镜像冒烟 compose + K8s manifests）
├── frontend/                   # React 前端
├── start_services.py           # 单机一键启动所有 Agent 服务
├── pyproject.toml              # 项目依赖与配置
└── uv.lock                     # 依赖版本锁定
```

## 分布式部署

各 Agent 是独立进程（A2A 协议互联），天然支持分散到不同机器：

```bash
# 机器 A：主智能体
uv run uvicorn agents.orchestrator.server:app --host 0.0.0.0 --port 8000

# 机器 B：网络搜索 Agent
uv run uvicorn agents.network_search.server:app --host 0.0.0.0 --port 8001

# 机器 C：向量检索 Agent（外置 ChromaDB 时设置 CHROMA_HOST 指向 server 地址）
CHROMA_HOST=<chroma地址> uv run uvicorn agents.vector_search.server:app --host 0.0.0.0 --port 8004
```

服务地址全部通过环境变量覆盖，无需改代码：

- orchestrator 侧：`SUBAGENT_NETWORK_SEARCH_URL`、`SUBAGENT_DATABASE_QUERY_URL`、`SUBAGENT_VECTOR_SEARCH_URL`、`SUBAGENT_MEMORY_AGENT_URL`、`SUBAGENT_DOCUMENT_WRITER_URL`（默认 localhost，见 `.env.example` 末尾）
- 各子智能体侧：`A2A_BASE_URL`（本服务对外广播地址，Agent Card 发现用）
- database_query 侧：`MCP_MYSQL_SERVER_URL`

> 依赖说明：`pyproject.toml` 的 `[project.optional-dependencies]` 是 extras（`uv sync --extra <名字>`），且核心依赖已覆盖全部基础能力，extras 只影响个别增量包，不做真正的镜像瘦身；容器化部署统一用完整依赖（见 `deploy/`）。

## K8s 容器化部署

支持 minikube 容器化部署：中间件（MySQL + ChromaDB server）留在宿主机 docker compose，8 个 Agent 服务 + 前端全部进集群，镜像与 manifests 见 [`deploy/`](deploy/)，完整步骤见 [`deploy/k8s/README.md`](deploy/k8s/README.md)。
