"""
向量检索配置加载

复用项目 .env 中的 LLM API 配置（API_KEY / BASE_URL），
额外读取 ChromaDB 持久化路径和 Embedding 模型名。
"""

import os
from dotenv import find_dotenv, load_dotenv

load_dotenv(find_dotenv(), override=True)

# Embedding API 配置：优先用独立配置，未设置时回退到 LLM 的 API_KEY/BASE_URL
# 因为 DeepSeek 等部分 LLM 提供商不支持 Embedding 接口
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY") or os.getenv("API_KEY")
EMBEDDING_BASE_URL = os.getenv("EMBEDDING_BASE_URL") or os.getenv("BASE_URL")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-large")

# ChromaDB 持久化目录（内嵌模式使用）
CHROMA_PERSIST_DIR = os.getenv("CHROMA_PERSIST_DIR", "./chroma_db")

# ChromaDB 部署形态：设置 CHROMA_HOST 后使用外部 server（HTTP client），
# 未设置时保持内嵌 PersistentClient，本地单机开发流程不变
CHROMA_HOST = os.getenv("CHROMA_HOST", "")
CHROMA_PORT = int(os.getenv("CHROMA_PORT", "8000"))

# 检索参数
# 粗排召回数：dense + BM25 经 RRF 融合后，每路返回 top K 个 chunk
HYBRID_TOP_K = int(os.getenv("VECTOR_SEARCH_TOP_K", "20"))
QUERY_VARIANTS = int(os.getenv("VECTOR_SEARCH_VARIANTS", "3"))
CHUNK_SIZE = int(os.getenv("VECTOR_CHUNK_SIZE", "800"))
CHUNK_OVERLAP = int(os.getenv("VECTOR_CHUNK_OVERLAP", "150"))

# Rerank 精排参数
# 多路召回合并去重后，进入精排的候选池大小
RERANK_CANDIDATE_K = int(os.getenv("VECTOR_RERANK_CANDIDATE_K", "20"))
# 精排融合后最终写入 prompt 的结果数
RERANK_TOP_K = int(os.getenv("VECTOR_RERANK_TOP_K", "3"))
# 拒答阈值：rerank relevance_score 低于该值视为不相关，整条检索返回 MISS
RERANK_THRESHOLD = float(os.getenv("VECTOR_RERANK_THRESHOLD", "0.3"))

# Rerank 服务配置（硅基流动 BGE-Reranker-v2-m3）
RERANK_API_KEY = os.getenv("RERANK_API_KEY", "")
RERANK_BASE_URL = os.getenv("RERANK_BASE_URL", "https://api.siliconflow.cn/v1")
RERANK_MODEL = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
