"""混合知识检索引擎包（双模式：纯 jieba BM25 + 外部 Embedding/Rerank API）。"""

from .retriever import (
    KnowledgeChunk,
    KnowledgeRetriever,
    asearch_knowledge_chunks,
    get_retriever,
    search_knowledge_chunks,
)

__all__ = [
    "KnowledgeChunk",
    "KnowledgeRetriever",
    "asearch_knowledge_chunks",
    "get_retriever",
    "search_knowledge_chunks",
]
