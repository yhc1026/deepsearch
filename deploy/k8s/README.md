# DeepSearch K8s 容器化部署

部署模式与 OJ-Ssystem 一致：**中间件留在集群外宿主机**（docker compose 运行 PostgreSQL 与 ChromaDB），**应用层全部进集群**（minikube 通过 `host.minikube.internal` 访问宿主机中间件）。

## 架构总览

```
宿主机 docker compose（docker/docker-compose.yaml）
├── postgres:16           → 宿主机 5433（避开 OJ 的 oj-postgres 5432）
└── chromadb/chroma:1.5.9  → 宿主机 8001（server 模式）

Namespace: deepsearch
├── ConfigMap/Secret      → 环境变量契约（见 .env.example 的 K8s 段）
├── PVC session-files(RWX) → orchestrator + document-writer 共享会话文件
├── Deployment ×7（共用镜像 deepsearch-agents:1.0.0，运行时选服务）
│     orchestrator(8000, WS+REST, 单副本)
│     network-search(8001)  database-query(8002)
│     vector-search(8004)   memory-agent(8005)    document-writer(8006)
│     summary-agent(常驻循环，无 HTTP)
├── Deployment frontend(80) → nginx 静态资源 + /api /ws 反代 orchestrator
└── Ingress deepsearch.local → frontend
```

调用链：前端 → Ingress → frontend(nginx) → orchestrator → A2A 调用各子智能体；vector-search / memory-agent → 宿主机 ChromaDB；database-query → 宿主机 PostgreSQL。

## 前置条件

- minikube 已安装并启动，且 `minikube addons enable ingress`
- 本机 docker 可用（构建镜像）
- 项目根目录已有 `.env`（真实 API Key）

## 部署步骤

### 1. 启动宿主机中间件

```bash
cd docker && docker compose up -d
```

PostgreSQL 首次启动自动执行 `postgres/session.sql`（会话/鉴权 users/sessions/conversations）建库；ChromaDB 数据在 named volume `deepsearch_chroma_data` 中。

### 2. 构建并导入镜像

```bash
# 项目根目录
docker build -t deepsearch-agents:1.0.0 .
docker build -t deepsearch-frontend:1.0.0 frontend/

# 导入 minikube
minikube image load deepsearch-agents:1.0.0
minikube image load deepsearch-frontend:1.0.0
```

### 3. 填写 Secret

```bash
cp deploy/k8s/02-secret.example.yaml deploy/k8s/02-secret.yaml
```

编辑 `02-secret.yaml`，把 `API_KEY`、`TAVILY_API_KEY`、`RERANK_API_KEY`、`EMBEDDING_API_KEY` 等占位值替换为真实 Key（该文件已被 `.gitignore` 忽略，**不要提交到仓库**）。字段与 `.env` 的密钥项一一对应。

### 4. 应用 manifests

```bash
kubectl apply -f deploy/k8s/
```

文件按编号排序，天然满足应用顺序：namespace → configmap/secret → PVC → deployments → services → frontend → ingress。

### 5. 配置访问入口

```bash
# 把 minikube IP 写入 hosts（管理员权限）
minikube ip
# <minikube ip>  deepsearch.local
```

浏览器访问 `http://deepsearch.local`。

### 6. 验证

```bash
kubectl get pods -n deepsearch          # 全部 Running/Ready
kubectl logs -n deepsearch deploy/orchestrator | tail
curl http://deepsearch.local/api/...    # 前端登录/提交任务走通即全链路 OK
```

链路自检：提交一个搜索任务（走 network-search），再提交一个带附件的文档撰写任务（走 document-writer，验证 RWX 共享盘）。

## 存量数据迁移（可选）

- **ChromaDB**：宿主机本地开发时向量存在 `./chroma_db`。迁移到 server 模式：

  ```bash
  docker cp chroma_db/. deepsearch-chroma:/data/
  docker compose -f docker/docker-compose.yaml restart chroma
  ```

  （chroma server 就是持久化目录 + HTTP 壳，同版本族可直接继承；或用 `agents/vector_search/ingest_data.py` 重新入库）

- **PostgreSQL**：`docker/postgres/session.sql` 只在 named volume 首次初始化时执行；已有本地数据用 `pg_dump` 导出后导入新实例。

## 与单机部署的关系

`start_services.py` 单机模式不受影响，两者可并存：

| | 单机（start_services.py） | K8s |
|---|---|---|
| 子智能体地址 | localhost（代码默认值） | ConfigMap 注入 |
| ChromaDB | 内嵌 PersistentClient | HTTP client → 宿主机 server |
| 会话文件 | 项目根 output/updated | RWX PVC /data |
| PostgreSQL | localhost:5433 | host.minikube.internal:5433 |

## 已知限制

- **orchestrator 单副本**：WebSocket 会话与 monitor 事件推送都在进程内，扩副本需先把推送链路改为 Redis pub/sub 或会话粘滞。
- **host.minikube.internal 仅 minikube 有效**：换真实集群时把 `01-configmap.yaml` 的 `POSTGRES_HOST`/`CHROMA_HOST` 改为实际地址（NodePort/LoadBalancer/内网 IP）。
- **镜像构建**：`ghcr.io/astral-sh/uv:0.9` 拉取失败时改为本机 `uv --version` 对应的具体标签。
- 可观测性（Prometheus/Grafana 对接 OJ 的 oj-prometheus）另行单独实施，不在本 manifests 范围内。
