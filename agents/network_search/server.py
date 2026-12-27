"""
网络搜索智能体服务 (Port 8001)

独立的 A2A Agent 服务，封装 Tavily 互联网搜索能力。
固定流程：优先检索一次；结果不可用时由 LLM 改写 query 重试，规则引擎判定 HIT/MISS/ERROR。

启动方式: uv run uvicorn agents.network_search.server:app --port 8001
"""

import asyncio
import os

from langchain_core.messages import HumanMessage, SystemMessage

from shared.A2A_base_service import A2AAgentService
from shared.agent_result import ERROR, HIT, MISS, make_result
from shared.prompts import sub_agents_content
from shared.llm import model
from shared.token_usage import add_usage
from agents.network_search.tavily_tool import internet_search

tavily_config = sub_agents_content["tavily"]

_MAX_ATTEMPTS = 3
_MIN_CONTENT_CHARS = 50


def _format_results(items: list[dict]) -> str:
    blocks = []
    for i, item in enumerate(items, 1):
        blocks.append(
            f"[{i}] {item.get('title', '')}\n{item.get('url', '')}\n{item.get('content', '')}"
        )
    return "\n\n".join(blocks)


def _is_usable(items: list[dict]) -> bool:
    """至少一条结果有足够长的正文，才认为本次检索可用。"""
    return any(len((it.get("content") or "").strip()) >= _MIN_CONTENT_CHARS for it in items)


async def _rewrite_query(query: str, items: list[dict]) -> str:
    preview = "\n".join(
        f"- {it.get('title', '')}: {(it.get('content') or '')[:100]}" for it in items[:5]
    ) or "（无结果）"
    try:
        resp = await model.ainvoke([
            SystemMessage(content="你是搜索关键词改写专家。只输出改写后的搜索查询语句，不要输出任何其他内容。"),
            HumanMessage(content=(
                f"原始查询：{query}\n\n上一次搜索结果：\n{preview}\n\n"
                "结果不理想，请换一个角度改写查询，使其更可能检索到有效信息。"
            )),
        ])
        add_usage(resp.usage_metadata)
        return str(resp.content).strip() or query
    except Exception:  # noqa: BLE001
        return query


async def handle(query: str) -> str:
    """优先检索一次；结果不可用时改写 query 重试，最多 _MAX_ATTEMPTS 次。"""
    current = query
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            result = await asyncio.to_thread(internet_search.invoke, {"query": current})
        except Exception as e:  # noqa: BLE001
            return make_result(ERROR, f"网络搜索异常: {e}")
        items = [it for it in (result.get("results") or []) if it.get("content") or it.get("title")]
        if _is_usable(items):
            return make_result(HIT, _format_results(items))
        if attempt < _MAX_ATTEMPTS:
            current = await _rewrite_query(query, items)
    return make_result(MISS, "网络搜索未返回有效结果")


service = A2AAgentService(
    name=tavily_config["name"],
    description=tavily_config["description"],
    tools=[internet_search],
    system_prompt=tavily_config["system_prompt"],
    # 对外广播地址（Agent Card 发现用）：容器化部署时通过 A2A_BASE_URL 覆盖为集群内 DNS
    base_url=os.getenv("A2A_BASE_URL", "http://localhost:8001"),
    handler=handle,
)

service.create_agent()
app = service.build_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8001)
