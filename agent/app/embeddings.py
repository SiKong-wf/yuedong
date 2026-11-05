import logging
import os
import threading
from typing import Any

from fastembed import TextEmbedding

from .config import settings

logger = logging.getLogger(__name__)

# bge 中文模型的检索指令：只加在 query 上，文档侧不加
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


class FastEmbedEmbeddingFunction:
    """基于 fastembed(ONNX) 的中文向量化，无需 torch。"""

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name or settings.embedding_model
        self._model: TextEmbedding | None = None
        self._lock = threading.Lock()

    @property
    def model(self) -> TextEmbedding:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    if settings.hf_endpoint:
                        os.environ.setdefault("HF_ENDPOINT", settings.hf_endpoint)
                    logger.info("loading embedding model %s", self.model_name)
                    self._model = TextEmbedding(
                        model_name=self.model_name,
                        cache_dir=str(settings.model_path),
                    )
        return self._model

    def __call__(self, input: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self.model.embed(list(input))]

    def embed_query(self, input: list[str]) -> list[list[float]]:
        queries = [f"{QUERY_INSTRUCTION}{text}" for text in input]
        return [vector.tolist() for vector in self.model.embed(queries)]

    @staticmethod
    def name() -> str:
        return "fastembed-bge-small-zh"

    def get_config(self) -> dict[str, Any]:
        return {"model_name": self.model_name}
