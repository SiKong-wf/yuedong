"""外部稠密向量编码器：支持 OpenAI 兼容 Embedding API（阿里云百炼 / 硅基流动 / Jina）。

设计约束：
- 仅保留外部真实语义 Embedding API，彻底移除本地轻量模型与 Query LRU 缓存；
- 保留静态知识库切片磁盘向量缓存（按目录 MD5 指纹 + 接口地址 + 模型名原子落盘，进程重启零重编码）；
- 提供原生异步 `httpx.AsyncClient`（供 FastAPI 主链路非阻塞并发）与同步 `httpx.Client`（兼容离线评测与 MCP）；
- 缺 Key、超时或网络异常一律降级返回空列表并记录 error，绝不阻断对话主链路。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Any
import uuid

import httpx

DEFAULT_API_EMBED_MODEL = "BAAI/bge-m3"

_LOCK = threading.Lock()
_API_CACHE: dict[tuple[str, str, str, float, str], "ApiDenseEmbedder"] = {}


class ApiDenseEmbedder:
    """外部 OpenAI 兼容 Embedding API 客户端（保留静态切片磁盘缓存，支持同步/原生异步双入口）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_name: str = DEFAULT_API_EMBED_MODEL,
        timeout_sec: float = 4.0,
        cache_dir: Path | None = None,
        client: httpx.Client | None = None,
        async_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").strip().rstrip("/")
        self.model_name = (model_name or DEFAULT_API_EMBED_MODEL).strip()
        self.timeout_sec = max(0.5, float(timeout_sec or 4.0))
        self.cache_dir = cache_dir
        self._owns_client = client is None
        self._client = client
        self._owns_async_client = async_client is None
        self._async_client = async_client
        self._async_client_loop: asyncio.AbstractEventLoop | None = None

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

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _batch_step(self, batch_size: int) -> int:
        step = max(1, int(batch_size or 32))
        # 阿里云百炼 text-embedding-v4 硬限制单批最多 10 条
        if "dashscope" in self.base_url.lower() or "aliyuncs.com" in self.base_url.lower():
            step = min(step, 10)
        return step

    def _parse_embed_payload(self, resp: httpx.Response, expected_len: int) -> list[list[float]] | None:
        if resp.status_code >= 400:
            self.error = f"HTTP {resp.status_code}: {resp.text[:180]}"
            return None
        payload = resp.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) != expected_len:
            self.error = "embedding API returned unexpected data length"
            return None
        ordered = sorted(
            rows,
            key=lambda r: int(r.get("index", 0)) if isinstance(r, dict) else 0,
        )
        vecs: list[list[float]] = []
        for row in ordered:
            vec = row.get("embedding") if isinstance(row, dict) else None
            if not isinstance(vec, list) or not vec:
                self.error = "embedding API returned empty vector"
                return None
            vecs.append([float(v) for v in vec])
        return vecs

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                timeout=self.timeout_sec,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
            self._owns_client = True
        return self._client

    def _get_async_client(self) -> httpx.AsyncClient:
        current_loop = asyncio.get_running_loop()
        if not self._owns_async_client and self._async_client is not None and not self._async_client.is_closed:
            return self._async_client
        if (
            self._async_client is None
            or self._async_client.is_closed
            or (self._async_client_loop is not None and self._async_client_loop is not current_loop)
        ):
            self._async_client = httpx.AsyncClient(
                timeout=self.timeout_sec,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            )
            self._owns_async_client = True
            self._async_client_loop = current_loop
        return self._async_client

    def close(self) -> None:
        if self._owns_client and self._client is not None and not self._client.is_closed:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass

    async def aclose(self) -> None:
        self.close()
        if self._owns_async_client and self._async_client is not None and not self._async_client.is_closed:
            try:
                await self._async_client.aclose()
            except Exception:  # noqa: BLE001
                pass
        self._async_client = None
        self._async_client_loop = None

    def embed(self, texts: list[str], *, batch_size: int = 32) -> list[list[float]]:
        """同步批量请求外部 /embeddings 接口；任一批次失败返回空列表并记录 error。"""
        if not self.available or not texts:
            return []
        headers = self._headers()
        endpoint = self._endpoint()
        client = self._get_client()
        step = self._batch_step(batch_size)
        all_vecs: list[list[float]] = []
        try:
            for start in range(0, len(texts), step):
                batch = [str(t or "")[:4000] for t in texts[start : start + step]]
                resp = client.post(
                    endpoint,
                    headers=headers,
                    json={"model": self.model_name, "input": batch},
                )
                parsed = self._parse_embed_payload(resp, len(batch))
                if parsed is None:
                    return []
                all_vecs.extend(parsed)
            self.error = None
            return all_vecs
        except Exception as exc:  # noqa: BLE001 - 网络/超时均降级，不阻断主链路
            self.error = f"api embed failed: {type(exc).__name__}: {exc}"[:240]
            return []

    async def aembed(
        self,
        texts: list[str],
        *,
        batch_size: int = 32,
        max_concurrency: int = 3,
    ) -> list[list[float]]:
        """原生异步批量请求外部 /embeddings 接口（不阻塞 FastAPI 事件循环）。"""
        if not self.available or not texts:
            return []
        headers = self._headers()
        endpoint = self._endpoint()
        client = self._get_async_client()
        step = self._batch_step(batch_size)
        batches = [
            [str(t or "")[:4000] for t in texts[start : start + step]]
            for start in range(0, len(texts), step)
        ]

        sem = asyncio.Semaphore(max(1, int(max_concurrency or 3)))

        async def _encode_one(batch: list[str]) -> list[list[float]] | None:
            async with sem:
                resp = await client.post(
                    endpoint,
                    headers=headers,
                    json={"model": self.model_name, "input": batch},
                )
                return self._parse_embed_payload(resp, len(batch))

        try:
            if len(batches) == 1:
                parsed = await _encode_one(batches[0])
                if parsed is None:
                    return []
                self.error = None
                return parsed

            results = await asyncio.gather(*(_encode_one(b) for b in batches))
            all_vecs: list[list[float]] = []
            for part in results:
                if part is None:
                    return []
                all_vecs.extend(part)
            self.error = None
            return all_vecs
        except Exception as exc:  # noqa: BLE001 - 网络/超时均降级，不阻断主链路
            self.error = f"api embed failed: {type(exc).__name__}: {exc}"[:240]
            return []

    def embed_query(self, query: str) -> list[float] | None:
        """同步单条查询向量编码（无 Query 缓存）。"""
        q = (query or "").strip()
        if not q or not self.available:
            return None
        vecs = self.embed([q], batch_size=1)
        return vecs[0] if vecs else None

    async def aembed_query(self, query: str) -> list[float] | None:
        """异步单条查询向量编码（无 Query 缓存，不阻塞事件循环）。"""
        q = (query or "").strip()
        if not q or not self.available:
            return None
        vecs = await self.aembed([q], batch_size=1)
        return vecs[0] if vecs else None

    def _corpus_cache_file(self, corpus_fingerprint: str) -> Path | None:
        if self.cache_dir is None:
            return None
        raw_key = f"{corpus_fingerprint}|{self.base_url}|{self.model_name}"
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"emb_{digest}.json"

    def _load_corpus_cache(
        self, corpus_fingerprint: str, expected_count: int
    ) -> list[list[float]] | None:
        cache_file = self._corpus_cache_file(corpus_fingerprint)
        if cache_file is None or not cache_file.exists():
            return None
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            vectors = cached.get("vectors") if isinstance(cached, dict) else None
            if (
                isinstance(cached, dict)
                and cached.get("model") == self.model_name
                and cached.get("fingerprint") == corpus_fingerprint
                and isinstance(vectors, list)
                and len(vectors) == expected_count
                and all(isinstance(v, list) and len(v) > 0 for v in vectors)
            ):
                self.error = None
                return [[float(x) for x in v] for v in vectors]
        except (OSError, ValueError, TypeError):
            pass
        return None

    def _save_corpus_cache(self, corpus_fingerprint: str, vectors: list[list[float]]) -> None:
        cache_file = self._corpus_cache_file(corpus_fingerprint)
        if cache_file is None:
            return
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

    def embed_corpus_cached(
        self,
        corpus_fingerprint: str,
        texts: list[str],
    ) -> tuple[list[list[float]], bool]:
        """同步编码静态知识库切片并持久化磁盘缓存；返回 (vectors, cache_hit)。"""
        if not texts:
            return [], False
        cached = self._load_corpus_cache(corpus_fingerprint, len(texts))
        if cached is not None:
            return cached, True
        vectors = self.embed(texts)
        if not vectors or len(vectors) != len(texts):
            return [], False
        self._save_corpus_cache(corpus_fingerprint, vectors)
        return vectors, False

    async def aembed_corpus_cached(
        self,
        corpus_fingerprint: str,
        texts: list[str],
    ) -> tuple[list[list[float]], bool]:
        """异步编码静态知识库切片并持久化磁盘缓存；返回 (vectors, cache_hit)。"""
        if not texts:
            return [], False
        cached = self._load_corpus_cache(corpus_fingerprint, len(texts))
        if cached is not None:
            return cached, True
        vectors = await self.aembed(texts)
        if not vectors or len(vectors) != len(texts):
            return [], False
        self._save_corpus_cache(corpus_fingerprint, vectors)
        return vectors, False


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
        for inst in _API_CACHE.values():
            inst.close()
        _API_CACHE.clear()


async def aclose_embedder_clients() -> None:
    """优雅关闭全部同步/异步 Embedding HTTP 客户端连接池（供 FastAPI lifespan 停机调用）。"""
    with _LOCK:
        instances = list(_API_CACHE.values())
        _API_CACHE.clear()
    for inst in instances:
        await inst.aclose()
