"""
向量检索智能体服务 (Port 8004)

独立的 A2A Agent 服务，封装基于 ChromaDB + OpenAI Embedding 的混合检索能力。
固定流程：直接调用 search_knowledge_base，信封（code/score）由检索函数按规则确定性生成。

启动方式: uv run uvicorn agents.vector_search.server:app --port 8004
"""

import asyncio
import os

from shared.A2A_base_service import A2AAgentService
from shared.prompts import sub_agents_content
from agents.vector_search.retrieval_tools import search_knowledge_base

vector_config = sub_agents_content["vector_search"]


async def handle(query: str) -> str:
    """固定流程：多路混合检索 + rerank，阈值门控判定 HIT/MISS 由检索函数内部完成。"""
    return await asyncio.to_thread(search_knowledge_base.invoke, {"query": query})


service = A2AAgentService(
    name=vector_config["name"],
    description=vector_config["description"],
    tools=[search_knowledge_base],
    system_prompt=vector_config["system_prompt"],
    # 对外广播地址（Agent Card 发现用）：容器化部署时通过 A2A_BASE_URL 覆盖为集群内 DNS
    base_url=os.getenv("A2A_BASE_URL", "http://localhost:8004"),
    handler=handle,
)

service.create_agent()
app = service.build_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8004)
