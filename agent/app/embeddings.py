"""文本向量化：基于 fastembed(ONNX) 的 bge-small-zh 中文模型。

在架构中的角色：为知识库切块（RAG）和长期记忆提供 512 维向量，是 pgvector 检索的
输入端。query 侧加 bge 检索指令，文档侧不加，两侧必须使用同一模型。

被谁调用：app/rag.py、app/memory/context.py、app/memory/extractor.py、脚本与冒烟测试。
依赖：config.settings（embedding_model / model_path / hf_endpoint）。
"""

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
        """记录模型名并准备懒加载用的锁，模型在首次调用时才加载。"""
        self.model_name = model_name or settings.embedding_model
        self._model: TextEmbedding | None = None
        self._lock = threading.Lock()

    @property
    def model(self) -> TextEmbedding:
        """懒加载模型：首次使用时才下载/加载，双检锁保证只初始化一次。"""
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
        """向量化文档文本（不加检索指令）。"""
        return [vector.tolist() for vector in self.model.embed(list(input))]

    def embed_query(self, input: list[str]) -> list[list[float]]:
        """向量化查询文本，自动拼接 bge 检索指令以提升召回。"""
        queries = [f"{QUERY_INSTRUCTION}{text}" for text in input]
        return [vector.tolist() for vector in self.model.embed(queries)]

    @staticmethod
    def name() -> str:
        """模型标识，用于 LangChain 风格接口的兼容。"""
        return "fastembed-bge-small-zh"

    def get_config(self) -> dict[str, Any]:
        """返回模型配置，便于记录/复现。"""
        return {"model_name": self.model_name}
