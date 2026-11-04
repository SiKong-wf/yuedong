import logging
from pathlib import Path
from typing import Any

import chromadb

from .config import settings
from .embeddings import FastEmbedEmbeddingFunction

logger = logging.getLogger(__name__)

COLLECTION_NAME = "yuedong_knowledge_zh"


class RagService:
    def __init__(self) -> None:
        self.client = chromadb.PersistentClient(path=str(settings.chroma_path))
        self.embedding = FastEmbedEmbeddingFunction()
        self.collection = self._get_collection()

    def _get_collection(self):
        return self.client.get_or_create_collection(
            name=COLLECTION_NAME,
            embedding_function=self.embedding,
            metadata={"hnsw:space": "cosine"},
        )

    def ingest(self, force: bool = False) -> int:
        if not force and self.collection.count() > 0:
            return self.collection.count()

        files = sorted(settings.knowledge_path.glob("*.md"))
        documents: list[str] = []
        metadatas: list[dict[str, Any]] = []
        ids: list[str] = []

        for file in files:
            text = file.read_text(encoding="utf-8").strip()
            chunks = self._chunks(text)
            for index, chunk in enumerate(chunks):
                documents.append(chunk)
                metadatas.append({"source": file.name, "chunk": index})
                ids.append(f"{file.stem}-{index}")

        if not documents:
            logger.warning("knowledge dir has no markdown files: %s", settings.knowledge_path)
            return 0

        if force and self.collection.count() > 0:
            self.client.delete_collection(COLLECTION_NAME)
            self.collection = self._get_collection()
        self.collection.add(ids=ids, documents=documents, metadatas=metadatas)
        logger.info("ingested %s knowledge chunks", len(documents))
        return len(documents)

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        if not query.strip() or self.collection.count() == 0:
            return []
        result = self.collection.query(query_texts=[query], n_results=top_k)
        documents = result.get("documents", [[]])[0]
        metadatas = result.get("metadatas", [[]])[0]
        distances = result.get("distances", [[]])[0]
        items: list[dict[str, Any]] = []
        for idx, document in enumerate(documents):
            metadata = metadatas[idx] if idx < len(metadatas) else {}
            distance = distances[idx] if idx < len(distances) else None
            items.append({
                "content": document,
                "source": (metadata or {}).get("source", "unknown"),
                "distance": distance,
            })
        return items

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
