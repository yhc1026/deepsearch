# DeepSearch 全量服务镜像
#
# 一个镜像承载全部 Agent 服务，运行时通过环境变量选择启动目标：
#   AGENT_APP  — uvicorn 应用路径，如 agents.orchestrator.server:app
#   AGENT_PORT — 监听端口
# 各服务对应的取值见 deploy/k8s/04-agent-deployments.yaml
#
# 构建（在项目根目录执行）：docker build -t deepsearch-agents:1.0.0 .

FROM python:3.12-slim

ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=0 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple

# uv：改用 pip 安装，避免拉取 ghcr.io/astral-sh/uv 镜像（部分网络环境下 ghcr 不可达）。
# 版本与本机一致（0.12.0），兼容 uv.lock revision 3。
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple uv==0.12.0

# 时区数据（slim 基础镜像不带 tzdata）
# 国内网络直连 deb.debian.org 易 502/超时，改用阿里云 Debian 镜像源
RUN sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true \
    && sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list 2>/dev/null || true \
    && apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先拷贝依赖清单并安装（利用 Docker 层缓存，代码改动不触发依赖重装）
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --compile-bytecode --index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 业务代码（shared/ 为公共库，必须与 agents/ 同级）
COPY agents/ ./agents/
COPY shared/ ./shared/

# 数据根目录：K8s 部署时由 RWX PVC 挂载覆盖（output / updated / checkpoints）
ENV DATA_ROOT=/data
RUN mkdir -p /data

# uvicorn 启动（shell 形式以支持环境变量展开；CWD=/app 保证 agents.* 可导入）
ENV AGENT_APP=agents.orchestrator.server:app \
    AGENT_PORT=8000
CMD /app/.venv/bin/python -m uvicorn ${AGENT_APP} --host 0.0.0.0 --port ${AGENT_PORT} --no-access-log --log-level warning
