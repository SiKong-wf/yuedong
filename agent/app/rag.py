"""知识库 RAG：把 knowledge/*.md 切块向量化进 pgvector，并提供语义检索。

在架构中的角色：为“训练建议/积分规则/平台使用”类问题提供带来源的依据，通过
search_knowledge 工具暴露给模型。向量与业务数据同库（knowledge_chunk 表）。

被谁调用：services/memory/api_knowledge.py（内部知识检索接口）、Memory Service 启动预热、
scripts/ingest.py（强制重建）；MCP 的 search_knowledge 工具已改为代理 Memory Service。
依赖：embeddings.FastEmbedEmbeddingFunction、db.SessionLocal、memory.models.KnowledgeChunk。
"""

import asyncio
import logging
from typing import Any

from sqlalchemy import delete, func, select, text

from .config import settings
from .db import SessionLocal
from .embeddings import FastEmbedEmbeddingFunction
from .memory.models import KnowledgeChunk

logger = logging.getLogger(__name__)


class RagService:
    """知识库入库与检索服务，进程内单例使用。"""

    def __init__(self) -> None:
        """复用同一个向量化实例，模型加载只发生一次。"""
        self.embedding = FastEmbedEmbeddingFunction()

    async def ingest(self, force: bool = False) -> int:
        """把知识库 Markdown 切块并写入 knowledge_chunk。

        force=False 时表里已有数据就直接返回条数（避免每次启动重复向量化）；
        force=True 时先清空再重建。返回当前切块总数。
        """
        async with SessionLocal() as session:
            current = await session.scalar(select(func.count()).select_from(KnowledgeChunk))
            if not force and current:
                return int(current)

            documents: list[str] = []
            sources: list[str] = []
            indexes: list[int] = []
            for file in sorted(settings.knowledge_path.glob("*.md")):
                for index, chunk in enumerate(self._chunks(file.read_text(encoding="utf-8").strip())):
                    documents.append(chunk)
                    sources.append(file.name)
                    indexes.append(index)

            if not documents:
                logger.warning("knowledge dir has no markdown files: %s", settings.knowledge_path)
                return 0

            # 向量化是 CPU 密集的 ONNX 推理，放线程池执行，避免阻塞事件循环
            vectors = await asyncio.to_thread(self.embedding, documents)
            if force:
                await session.execute(delete(KnowledgeChunk))
            session.add_all([
                KnowledgeChunk(
                    source=source,
                    chunk_index=index,
                    content=document,
                    embedding=vector,
                )
                for source, index, document, vector in zip(sources, indexes, documents, vectors)
            ])
            await session.commit()
            logger.info("ingested %s knowledge chunks", len(documents))
            return len(documents)

    async def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        """按余弦距离召回最相关的知识片段，返回 content/source/distance。

        只用距离排序、不做阈值过滤：模型需要看到“检索到什么”，由它自己判断相关性。
        """
        if not query.strip():
            return []

        # 向量化是 CPU 密集的 ONNX 推理，放线程池执行，避免阻塞事件循环上的其他内部请求
        query_vector = (await asyncio.to_thread(self.embedding.embed_query, [query]))[0]
        async with SessionLocal() as session:
            # ef_search 越大召回越全但越慢；iterative_scan=relaxed_order 让带过滤的
            # HNSW 查询在候选不足时继续扫描，避免结果数量不够
            await session.execute(text("SET LOCAL hnsw.ef_search = 40"))
            await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
            # 禁用排序：让规划器直接走 HNSW 索引给出距离有序结果，避免 btree + Sort
            await session.execute(text("SET LOCAL enable_sort = off"))

            distance = KnowledgeChunk.embedding.cosine_distance(query_vector).label("distance")
            stmt = (
                select(KnowledgeChunk, distance)
                .order_by(distance)
                .limit(max(1, min(top_k, 20)))
            )
            rows = (await session.execute(stmt)).all()
            return [
                {
                    "content": chunk.content,
                    "source": chunk.source,
                    "distance": float(distance_value),
                }
                for chunk, distance_value in rows
            ]

    @staticmethod
    def _chunks(text: str, max_chars: int = 900) -> list[str]:
        """按空行/标题切块；单块超长时再按字符数硬切，保证不超过 900 字。"""
        # 以空行/标题切块，块过大时再按长度切
        sections = [part.strip() for part in text.split("\n\n") if part.strip()]
        chunks: list[str] = []
        for section in sections:
            while len(section) > max_chars:
                chunks.append(section[:max_chars])
                section = section[max_chars:]
            if section:
                chunks.append(section)
        return chunks


rag_service = RagService()
