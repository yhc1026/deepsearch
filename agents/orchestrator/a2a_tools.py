"""
A2A Agent 工具模块（官方 a2a-sdk）

为主智能体提供 4 个 LangChain 工具，每个工具封装对远程子智能体服务的调用。
通过 A2ACardResolver 自动发现子智能体，发送同步 message/send 请求，
从返回 Message 的 DataPart 中重建标准业务信封 JSON：{"code":"HIT|MISS|ERROR","content":"..."}
"""

from __future__ import annotations

import os

from a2a.client import ClientCallContext, ClientConfig, ClientFactory
from a2a.helpers.proto_helpers import (
    get_data_parts,
    get_text_parts,
    new_text_message,
)
from a2a.types import Role, SendMessageRequest
from google.protobuf import struct_pb2
from google.protobuf.json_format import ParseDict
from langchain_core.tools import tool

from shared.agent_result import ERROR, make_result, parse_result, parse_score
from shared.monitor import monitor
from shared.observability import inject_trace_metadata, tool_span
from shared.token_usage import add_usage

from agents.orchestrator.context import get_session_context

# 子智能体服务地址：默认单机部署指向 localhost；
# 容器化/K8s 部署时通过环境变量覆盖为集群内 Service DNS（见 deploy/k8s/01-configmap.yaml）
SUBAGENT_URLS = {
    "network_search": os.getenv("SUBAGENT_NETWORK_SEARCH_URL", "http://localhost:8001"),
    "database_query": os.getenv("SUBAGENT_DATABASE_QUERY_URL", "http://localhost:8002"),
    "vector_search": os.getenv("SUBAGENT_VECTOR_SEARCH_URL", "http://localhost:8004"),
    "memory_agent": os.getenv("SUBAGENT_MEMORY_AGENT_URL", "http://localhost:8005"),
    "document_writer": os.getenv("SUBAGENT_DOCUMENT_WRITER_URL", "http://localhost:8006"),
}

TIMEOUT_SECONDS = 120


async def _call_subagent(
    service_key: str,
    query: str,
    tool_name: str,
    metadata: dict | None = None,
) -> str:
    """通过官方 a2a-sdk 调用子智能体，始终返回标准信封 JSON 字符串。"""
    base_url = SUBAGENT_URLS[service_key]

    print(f"\033[37m  [SubAgent] → {tool_name} ({base_url})\033[0m")

    monitor.report_tool(
        tool_name=tool_name,
        args={"service": service_key, "query": query},
    )

    metadata = inject_trace_metadata(metadata)
    with tool_span(tool_name, {"service": service_key, "query": query}) as span:
        result = await _send_subagent(service_key, base_url, query, metadata)
        span.set_attribute("vision.result_preview", result[:1000])
        return result


async def _send_subagent(
    service_key: str, base_url: str, query: str, metadata: dict | None
) -> str:
    client = None
    try:
        factory = ClientFactory(ClientConfig(streaming=False))
        client = await factory.create_from_url(
            base_url,
            resolver_http_kwargs={"timeout": TIMEOUT_SECONDS},
        )

        request_kwargs: dict = {
            "message": new_text_message(query, role=Role.ROLE_USER)
        }
        if metadata:
            request_kwargs["metadata"] = ParseDict(metadata, struct_pb2.Struct())
        request = SendMessageRequest(**request_kwargs)

        async for stream_response in client.send_message(
            request,
            context=ClientCallContext(timeout=TIMEOUT_SECONDS),
        ):
            if not stream_response.HasField("message"):
                continue

            parts = stream_response.message.parts
            data_parts = get_data_parts(parts)
            if data_parts:
                data = data_parts[0]
                code, content = parse_result(data)
                score = parse_score(data)
                if isinstance(data, dict):
                    add_usage(data.get("usage"))
            else:
                text = "\n".join(get_text_parts(parts))
                code, content = parse_result(text)
                score = parse_score(text)
            return make_result(code, content, score=score)

        return make_result(ERROR, "子智能体返回了空结果")

    except Exception as e:  # noqa: BLE001
        return make_result(ERROR, f"调用子智能体 [{service_key}] 失败: {str(e)}")
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception:  # noqa: BLE001
                pass


@tool
async def call_network_search(query: str) -> str:
    """调用网络搜索助手，从互联网检索公开信息。

    重要：传入的 query 必须是自包含的完整搜索语句。你需要先对用户的原始问题进行重写:
    - 将相对时间转为绝对日期（如"昨天"→具体日期，"最近"→日期范围）
    - 补全搜索维度（如"天气"→"气温 降水 湿度 风速 天气状况"）
    - 消解指代（如"竞品"→具体公司/产品名称）

    适用场景：新闻、政策、行业趋势、天气、百科知识、网页资料等公开信息。
    """
    return await _call_subagent("network_search", query, "A2A-网络搜索助手")


@tool
async def call_database_query(query: str) -> str:
    """调用数据库查询助手，查询企业结构化业务数据。

    重要：传入的 query 必须是自包含的完整查询描述。你需要先对用户的原始问题进行重写:
    - 将相对时间转为绝对日期或日期范围
    - 描述需要查询的数据维度（如"模型名称、母公司、国家、发布日期、跑分记录"）
    - 说明筛选条件和聚合方式
    - 不要写 SQL 语句，用自然语言描述数据需求即可

    适用场景：大模型发布、美股行情、科技名人言论等科技结构化数据查询。
    """
    return await _call_subagent("database_query", query, "A2A-数据库查询助手")


@tool
async def call_vector_search(query: str, collection: str = "default") -> str:
    """调用向量检索助手，在内部向量知识库中执行混合检索（语义向量 + 关键词）。

    重要：传入的 query 必须是自包含的完整检索问题。你需要先对用户的原始问题进行重写:
    - 明确要检索的知识领域和主题
    - 消解指代和简称
    - 包含完整的关键词

    检索能力：支持多路召回（3 query 变体）、向量语义检索 + 关键词匹配的混合策略。
    适用场景：企业内部非结构化文档的知识检索。
    """
    return await _call_subagent("vector_search", query, "A2A-向量检索助手")


@tool
async def call_document_writer(query: str) -> str:
    """调用文档撰写助手，把整理好的内容生成为 Markdown 或 PDF 文档。

    重要：传入的 query 必须自包含地描述文档撰写需求，并把上游检索到的资料完整附上：
    - 明确文档标题、格式（Markdown / PDF）和章节结构要求
    - 把各上游步骤的原始数据一并带入（可用 {{step_X}} 引用），供撰写助手组织正文
    - 文档撰写助手会自行生成正文并写入文件，无需主智能体再拼装 Markdown

    适用场景：报告、周报、纪要、分析文档等最终交付物的生成与格式转换。
    """
    session_dir = get_session_context()
    metadata = {"session_dir": session_dir} if session_dir else None
    return await _call_subagent(
        "document_writer", query, "A2A-文档撰写助手", metadata=metadata
    )


async def call_memory_agent(message: str, metadata: dict | None = None) -> str:
    """向长期记忆 Agent 发送记忆提取请求（由 orchestrator 结尾 fire-and-forget 调用）。

    metadata 携带 user_id / source_session_id 等溯源字段，经 A2A request metadata
    传递，服务端注入工具调用，避免 LLM 转写。
    """
    return await _call_subagent("memory_agent", message, "A2A-记忆助手", metadata=metadata)
