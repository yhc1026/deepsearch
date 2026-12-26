"""
数据库查询智能体服务 (Port 8002)

独立的 A2A Agent 服务，封装 PostgreSQL 结构化数据查询能力。
Agent 通过 psycopg 直连 PostgreSQL 数据库，不再依赖独立的 MCP Server 中间层。

启动方式: uv run uvicorn agents.database_query.server:app --port 8002
"""

import logging
import os
from contextlib import asynccontextmanager

from shared.A2A_base_service import A2AAgentService
from shared.prompts import sub_agents_content
from shared.logger import setup_logging

logger = logging.getLogger(__name__)

db_config = sub_agents_content["db"]

# 直连 PostgreSQL 的三个工具：发现表名 → 预览数据 → 执行自定义 SQL
from agents.database_query.db_tools import execute_sql_query, get_table_data, list_sql_tables

service = A2AAgentService(
    name=db_config["name"],
    description=db_config["description"],
    tools=[list_sql_tables, get_table_data, execute_sql_query],
    system_prompt=db_config["system_prompt"],
    skills_dir=db_config.get("skills_dir"),
    # 对外广播地址（Agent Card 发现用）：容器化部署时通过 A2A_BASE_URL 覆盖为集群内 DNS
    base_url=os.getenv("A2A_BASE_URL", "http://localhost:8002"),
)


@asynccontextmanager
async def db_lifespan(app):
    """FastAPI lifespan：初始化日志并创建直连 PostgreSQL 的 Agent。"""
    setup_logging(log_startup=False)
    service.create_agent()
    logger.info("数据库查询智能体启动成功（直连 PostgreSQL）")
    yield


app = service.build_app(lifespan=db_lifespan)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8002)
