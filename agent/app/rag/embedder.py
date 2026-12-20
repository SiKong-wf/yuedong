"""稠密向量编码器：支持外部 OpenAI 兼容 Embedding API（磁盘缓存 + Query LRU）与可选本地 fastembed。

设计约束：
- 本地 `DenseEmbedder` 默认不加载，仅在 `hybrid_bge_rerank` 模式懒加载；
- 外部 `ApiDenseEmbedder` 支持 SiliconFlow / 阿里云百炼 / Jina 等 `/embeddings` 接口，
  知识库切片向量按目录指纹+模型名持久化到本地缓存文件，零重复编码成本；
- 缺 Key、缺库、超时或网络异常一律降级返回空列表并记录 error，绝不阻塞主链路。
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any
import uuid

import httpx

DEFAULT_DENSE_MODEL = "BAAI/bge-small-zh-v1.5"
DEFAULT_API_EMBED_MODEL = "BAAI/bge-m3"

_LOCK = threading.Lock()
_CACHE: dict[str, "DenseEmbedder"] = {}
_API_CACHE: dict[tuple[str, str, str, float, str], "ApiDenseEmbedder"] = {}


class DenseEmbedder:
    """内存稠密向量编码器（onnxruntime CPU / fastembed）。"""

    def __init__(self, model_name: str = DEFAULT_DENSE_MODEL) -> None:
        self.model_name = model_name
        self.available = False
        self.backend = "unavailable"
        self.error: str | None = None
        self._model: Any = None
        try:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=model_name)
            self.available = True
            self.backend = "fastembed"
        except Exception as exc:  # noqa: BLE001 - 可选依赖，任何异常都降级
            self.error = f"{type(exc).__name__}: {exc}"[:240]

    def embed(self, texts: list[str]) -> list[list[float]]:
        """批量编码；失败置 available=False 并返回空列表。"""
        if not self.available or self._model is None or not texts:
            return []
        try:
            return [list(map(float, vec)) for vec in self._model.embed(list(texts))]
        except Exception as exc:  # noqa: BLE001
            self.available = False
            self.error = f"embed failed: {type(exc).__name__}: {exc}"[:240]
            return []


class ApiDenseEmbedder:
    """外部 OpenAI 兼容 Embedding API 客户端（切片向量磁盘缓存 + Query LRU 缓存）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_name: str = DEFAULT_API_EMBED_MODEL,
        timeout_sec: float = 4.0,
        cache_dir: Path | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").strip().rstrip("/")
        self.model_name = (model_name or DEFAULT_API_EMBED_MODEL).strip()
        self.timeout_sec = max(0.5, float(timeout_sec or 4.0))
        self.cache_dir = cache_dir
        self._owns_client = client is None
        self._client = client
        self._query_cache: OrderedDict[str, list[float]] = OrderedDict()
        self._query_cache_max = 256
        self._query_lock = threading.Lock()

        if self.api_key and self.base_url:
            self.available = True
            self.backend = "api"
            self.error: str | None = None
        else:
            self.available = False
            self.backend = "unavailable"
            self.error = "missing RAG_EMBEDDING_API_KEY or RAG_EMBEDDING_BASE_URL"

    def _endpoint(self) -> str:
        if self.base_url.endswith("/embeddings"):
            return self.base_url
        return f"{self.base_url}/embeddings"

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                timeout=self.timeout_sec,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
            self._owns_client = True
        return self._client

    def close(self) -> None:
        if self._owns_client and self._client is not None and not self._client.is_closed:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass

    def embed(self, texts: list[str], *, batch_size: int = 32) -> list[list[float]]:
        """批量请求外部 /embeddings 接口；任一批次失败返回空列表并记录 error。"""
        if not self.available or not texts:
            return []
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        all_vecs: list[list[float]] = []
        endpoint = self._endpoint()
        client = self._get_client()
        step = max(1, int(batch_size or 32))
        # 阿里云百炼 text-embedding-v4 硬限制单批最多 10 条
        if "dashscope" in self.base_url.lower() or "aliyuncs.com" in self.base_url.lower():
            step = min(step, 10)
        try:
            for start in range(0, len(texts), step):
                batch = [str(t or "")[:4000] for t in texts[start : start + step]]
                resp = client.post(
                    endpoint,
                    headers=headers,
                    json={"model": self.model_name, "input": batch},
                )
                if resp.status_code >= 400:
                    self.error = f"HTTP {resp.status_code}: {resp.text[:180]}"
                    return []
                payload = resp.json()
                rows = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(rows, list) or len(rows) != len(batch):
                    self.error = "embedding API returned unexpected data length"
                    return []
                ordered = sorted(
                    rows,
                    key=lambda r: int(r.get("index", 0)) if isinstance(r, dict) else 0,
                )
                for row in ordered:
                    vec = row.get("embedding") if isinstance(row, dict) else None
                    if not isinstance(vec, list) or not vec:
                        self.error = "embedding API returned empty vector"
                        return []
                    all_vecs.append([float(v) for v in vec])
            self.error = None
            return all_vecs
        except Exception as exc:  # noqa: BLE001 - 网络/超时均降级，不阻断主链路
            self.error = f"api embed failed: {type(exc).__name__}: {exc}"[:240]
            return []

    def embed_query(self, query: str) -> list[float] | None:
        """单条查询向量编码（带进程内 LRU 缓存）。"""
        q = (query or "").strip()
        if not q or not self.available:
            return None
        with self._query_lock:
            cached = self._query_cache.get(q)
            if cached is not None:
                self._query_cache.move_to_end(q)
                return cached
        vecs = self.embed([q], batch_size=1)
        if not vecs:
            return None
        vec = vecs[0]
        with self._query_lock:
            self._query_cache[q] = vec
            self._query_cache.move_to_end(q)
            while len(self._query_cache) > self._query_cache_max:
                self._query_cache.popitem(last=False)
        return vec

    def _corpus_cache_file(self, corpus_fingerprint: str) -> Path | None:
        if self.cache_dir is None:
            return None
        raw_key = f"{corpus_fingerprint}|{self.base_url}|{self.model_name}"
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"emb_{digest}.json"

    def embed_corpus_cached(
        self,
        corpus_fingerprint: str,
        texts: list[str],
    ) -> tuple[list[list[float]], bool]:
        """编码静态知识库切片并持久化磁盘缓存；返回 (vectors, cache_hit)。"""
        if not texts:
            return [], False
        cache_file = self._corpus_cache_file(corpus_fingerprint)
        if cache_file is not None and cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                vectors = cached.get("vectors") if isinstance(cached, dict) else None
                if (
                    isinstance(cached, dict)
                    and cached.get("model") == self.model_name
                    and cached.get("fingerprint") == corpus_fingerprint
                    and isinstance(vectors, list)
                    and len(vectors) == len(texts)
                    and all(isinstance(v, list) and len(v) > 0 for v in vectors)
                ):
                    self.error = None
                    return [[float(x) for x in v] for v in vectors], True
            except (OSError, ValueError, TypeError):
                pass

        vectors = self.embed(texts)
        if not vectors or len(vectors) != len(texts):
            return [], False

        if cache_file is not None:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache_file.with_name(f".{cache_file.name}.{uuid.uuid4().hex[:8]}.tmp")
                payload = {
                    "model": self.model_name,
                    "base_url": self.base_url,
                    "fingerprint": corpus_fingerprint,
                    "count": len(vectors),
                    "vectors": vectors,
                }
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache_file)
            except OSError:
                pass
        return vectors, False


def get_embedder(model_name: str = DEFAULT_DENSE_MODEL) -> DenseEmbedder:
    """按模型名缓存本地编码器实例（进程内只加载一次）。"""
    with _LOCK:
        cached = _CACHE.get(model_name)
        if cached is not None:
            return cached
        embedder = DenseEmbedder(model_name)
        _CACHE[model_name] = embedder
        return embedder


def get_api_embedder(
    *,
    api_key: str,
    base_url: str,
    model_name: str = DEFAULT_API_EMBED_MODEL,
    timeout_sec: float = 4.0,
    cache_dir: Path | None = None,
) -> ApiDenseEmbedder:
    """按配置指纹缓存外部 API 编码器实例。"""
    key = (
        (api_key or "").strip(),
        (base_url or "").strip().rstrip("/"),
        (model_name or DEFAULT_API_EMBED_MODEL).strip(),
        round(float(timeout_sec or 4.0), 2),
        str(cache_dir.resolve()) if cache_dir is not None else "",
    )
    with _LOCK:
        cached = _API_CACHE.get(key)
        if cached is not None:
            return cached
        embedder = ApiDenseEmbedder(
            api_key=key[0],
            base_url=key[1],
            model_name=key[2],
            timeout_sec=key[3],
            cache_dir=cache_dir,
        )
        _API_CACHE[key] = embedder
        return embedder


def reset_embedder_cache() -> None:
    with _LOCK:
        _CACHE.clear()
        for inst in _API_CACHE.values():
            inst.close()
        _API_CACHE.clear()
