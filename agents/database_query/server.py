"""
数据库查询智能体服务 (Port 8002)

独立的 A2A Agent 服务，封装 PostgreSQL 结构化数据查询能力。
固定流程：表结构直接放进提示词 → LLM 生成 SELECT SQL → 执行 → 规则判定。
ERROR/MISS 时把失败原因反馈给 LLM 重写 SQL 重试；HIT 立即返回信封；达到最大次数后由规则写信封。

启动方式: uv run uvicorn agents.database_query.server:app --port 8002
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from langchain_core.messages import HumanMessage, SystemMessage

from shared.A2A_base_service import A2AAgentService
from shared.agent_result import ERROR, HIT, MISS, make_result
from shared.prompts import sub_agents_content
from shared.llm import model
from shared.logger import setup_logging
from shared.token_usage import add_usage
from agents.database_query.db_tools import fetch_rows, get_schema

logger = logging.getLogger(__name__)

db_config = sub_agents_content["db"]

_MAX_ROWS = 500
_MAX_ATTEMPTS = 3

_SQL_SYSTEM_PROMPT = """你是 PostgreSQL 查询专家。根据给定的表结构，把用户的查询需求写成一条 PostgreSQL SELECT 语句。
要求：
1. 只输出 SQL 本身，不要解释，不要 markdown 代码块
2. 只允许 SELECT 或 WITH 开头的只读查询
3. 字段名、表名必须与表结构完全一致"""


def _strip_sql(text: str) -> str:
    sql = text.strip()
    if sql.startswith("```"):
        sql = sql.split("\n", 1)[1] if "\n" in sql else ""
        if sql.rstrip().endswith("```"):
            sql = sql.rstrip()[:-3]
    return sql.strip().rstrip(";").strip()


async def handle(query: str) -> str:
    """优先执行一次 SQL；ERROR/MISS 时反馈给 LLM 重写 SQL，最多 _MAX_ATTEMPTS 次。"""
    try:
        schema = await asyncio.to_thread(get_schema)
    except Exception as e:  # noqa: BLE001
        return make_result(ERROR, f"读取数据库结构失败: {e}")

    messages = [
        SystemMessage(content=_SQL_SYSTEM_PROMPT),
        HumanMessage(content=f"## 表结构\n{schema}\n\n## 查询需求\n{query}"),
    ]
    last_code, last_content = ERROR, "未执行 SQL"

    for _ in range(_MAX_ATTEMPTS):
        try:
            resp = await model.ainvoke(messages)
            add_usage(resp.usage_metadata)
            sql = _strip_sql(str(resp.content or ""))
        except Exception as e:  # noqa: BLE001
            return make_result(ERROR, f"生成 SQL 失败: {e}")

        if not sql.upper().startswith(("SELECT", "WITH")):
            last_code, last_content = ERROR, f"未生成合法的查询语句: {sql[:200]}"
            messages += [resp, HumanMessage(content="上一次输出不是合法的 SELECT 语句，请只输出一条 SELECT SQL。")]
            continue

        try:
            columns, rows = await asyncio.to_thread(fetch_rows, sql)
        except Exception as e:  # noqa: BLE001
            last_code, last_content = ERROR, f"SQL 执行失败: {e}"
            messages += [resp, HumanMessage(content=f"SQL 执行失败：{e}\n请根据表结构修正后重新输出一条 SELECT SQL。")]
            continue

        if rows:
            header = ",".join(columns)
            body = "\n".join(",".join(map(str, row)) for row in rows[:_MAX_ROWS])
            return make_result(HIT, f"{header}\n{body}")

        last_code, last_content = MISS, f"查询无结果，SQL：{sql}"
        messages += [resp, HumanMessage(content="上一次 SQL 查询返回 0 行。请检查筛选条件、日期范围、字段取值是否合理，重新输出一条 SELECT SQL。")]

    return make_result(last_code, last_content)


service = A2AAgentService(
    name=db_config["name"],
    description=db_config["description"],
    tools=[],
    system_prompt=db_config["system_prompt"],
    # 对外广播地址（Agent Card 发现用）：容器化部署时通过 A2A_BASE_URL 覆盖为集群内 DNS
    base_url=os.getenv("A2A_BASE_URL", "http://localhost:8002"),
    handler=handle,
)


@asynccontextmanager
async def db_lifespan(app):
    """FastAPI lifespan：初始化日志。"""
    setup_logging(log_startup=False)
    logger.info("数据库查询智能体启动成功（直连 PostgreSQL）")
    yield


app = service.build_app(lifespan=db_lifespan)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8002)
