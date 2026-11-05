import logging
from typing import Any

from sqlalchemy import delete, func, select, text

from .config import settings
from .db import SessionLocal
from .embeddings import FastEmbedEmbeddingFunction
from .memory.models import KnowledgeChunk

logger = logging.getLogger(__name__)


class RagService:
    def __init__(self) -> None:
        self.embedding = FastEmbedEmbeddingFunction()

    async def ingest(self, force: bool = False) -> int:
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

            vectors = self.embedding(documents)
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
        if not query.strip():
            return []

        query_vector = self.embedding.embed_query([query])[0]
        async with SessionLocal() as session:
            await session.execute(text("SET LOCAL hnsw.ef_search = 40"))
            await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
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
