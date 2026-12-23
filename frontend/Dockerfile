# DeepSearch 前端镜像：Vite 构建静态资源 + nginx 托管（SPA 回退 + API/WS 反代）
#
# 构建目录上下文为 frontend/：
#   cd frontend && docker build -t deepsearch-frontend:1.0.0 .
#
# /api 与 /ws 反代到 orchestrator（K8s 中为同 namespace 的 Service DNS，
# 冒烟 compose 中为同名 service），因此同一个镜像同时适用于 K8s Ingress
# 和本地 docker compose 冒烟环境。

FROM node:20-alpine AS build

ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable

WORKDIR /build
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY . .

# 同源部署："/" 使 API_BASE_URL 为空串、前端走相对路径请求（/api、/ws）
ENV VITE_API_BASE_URL=/
RUN pnpm build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/dist /usr/share/nginx/html
EXPOSE 80
