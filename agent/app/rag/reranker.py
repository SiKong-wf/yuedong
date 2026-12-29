"""外部交叉编码精排器：支持 OpenAI/Cohere 风格与阿里云百炼 DashScope Rerank API。

设计约束：
- 仅保留外部真实 Cross-Encoder Rerank API，彻底移除本地模型依赖；
- 支持 `/rerank`、阿里云百炼 `qwen3-rerank` (`/compatible-api/v1/reranks`) 与 `gte-rerank` (`/services/rerank/...`) 自动路由，
  无界 logit 自动通过 sigmoid 归一化到 [0, 1]；
- 提供原生异步 `httpx.AsyncClient`（供 FastAPI 主链路非阻塞并发）与同步 `httpx.Client`（兼容离线评测与 MCP）；
- 缺 Key、超时或网络异常一律返回 None 并记录 error，由 retriever 自动降级返回 RRF 结果。
"""

from __future__ import annotations

import asyncio
import math
import threading
from typing import Any

import httpx

DEFAULT_API_RERANK_MODEL = "BAAI/bge-reranker-v2-m3"

_LOCK = threading.Lock()
_API_CACHE: dict[tuple[str, str, str, str, float], "ApiCrossEncoderReranker"] = {}


def _normalize_rerank_scores(raw_scores: list[float]) -> list[float]:
    """将外部精排分统一映射到 [0, 1]（已在该区间则截断保留，无界 logit 自动走 sigmoid）。"""
    if not raw_scores:
        return []
    if all(0.0 <= s <= 1.0 for s in raw_scores):
        return [max(0.0, min(1.0, float(s))) for s in raw_scores]
    normalized: list[float] = []
    for s in raw_scores:
        clamped = max(-30.0, min(30.0, float(s)))
        normalized.append(1.0 / (1.0 + math.exp(-clamped)))
    return normalized


class ApiCrossEncoderReranker:
    """外部 HTTP Rerank API 客户端（支持 SiliconFlow / Jina / Cohere 风格与百炼 DashScope，同步/原生异步双入口）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_name: str = DEFAULT_API_RERANK_MODEL,
        provider: str = "openai_compat",
        timeout_sec: float = 4.0,
        client: httpx.Client | None = None,
        async_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").strip().rstrip("/")
        self.model_name = (model_name or DEFAULT_API_RERANK_MODEL).strip()
        self.provider = (provider or "openai_compat").strip().lower()
        self.timeout_sec = max(0.5, float(timeout_sec or 4.0))
        self._owns_client = client is None
        self._client = client
        self._owns_async_client = async_client is None
        self._async_client = async_client
        self._async_client_loop: asyncio.AbstractEventLoop | None = None

        if self.api_key and self.base_url:
            self.available = True
            self.backend = f"api:{self.provider}"
            self.error: str | None = None
        else:
            self.available = False
            self.backend = "unavailable"
            self.error = "missing RAG_RERANK_API_KEY or RAG_RERANK_BASE_URL"

    def _endpoint(self) -> str:
        if self.base_url.endswith(("/rerank", "/reranks", "/text-rerank")):
            return self.base_url
        if self.provider == "dashscope":
            if "/services/rerank" in self.base_url:
                return self.base_url
            if "/compatible-api/" in self.base_url or "maas.aliyuncs.com" in self.base_url:
                return f"{self.base_url}/reranks"
            if "/compatible-mode/" in self.base_url:
                if "qwen" in self.model_name.lower():
                    return self.base_url.replace("/compatible-mode/", "/compatible-api/") + "/reranks"
                root = self.base_url.split("/compatible-mode/")[0]
                return f"{root}/api/v1/services/rerank/text-rerank/text-rerank"
            return f"{self.base_url}/services/rerank/text-rerank/text-rerank"
        return f"{self.base_url}/rerank"

    def _build_request(self, query: str, documents: list[str]) -> tuple[str, dict[str, str], dict[str, Any], int]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        docs = [str(d or "")[:2000] for d in documents]
        endpoint = self._endpoint()
        if "/services/rerank" in endpoint:
            body: dict[str, Any] = {
                "model": self.model_name,
                "input": {"query": query, "documents": docs},
                "parameters": {"top_n": len(docs), "return_documents": False},
            }
        else:
            body = {
                "model": self.model_name,
                "query": query,
                "documents": docs,
                "top_n": len(docs),
            }
        return endpoint, headers, body, len(docs)

    def _parse_response(self, resp: httpx.Response, doc_count: int) -> list[float] | None:
        if resp.status_code >= 400:
            self.error = f"HTTP {resp.status_code}: {resp.text[:180]}"
            return None
        payload = resp.json()
        rows: Any = None
        if isinstance(payload, dict):
            if isinstance(payload.get("results"), list):
                rows = payload["results"]
            elif isinstance(payload.get("output"), dict) and isinstance(payload["output"].get("results"), list):
                rows = payload["output"]["results"]
            elif isinstance(payload.get("data"), list):
                rows = payload["data"]
        if not isinstance(rows, list) or not rows:
            self.error = "rerank API returned empty results"
            return None

        aligned = [0.0] * doc_count
        matched = 0
        for pos, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            idx = row.get("index", pos)
            val = row.get("relevance_score")
            if val is None:
                val = row.get("score")
            if isinstance(idx, int) and 0 <= idx < doc_count and isinstance(val, (int, float)):
                aligned[idx] = float(val)
                matched += 1
        if matched == 0:
            self.error = "rerank API results missing index/relevance_score"
            return None
        self.error = None
        return _normalize_rerank_scores(aligned)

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

    def score(self, query: str, documents: list[str]) -> list[float] | None:
        """同步请求 Rerank API，返回与 documents 等长且归一化到 [0, 1] 的相关性分；失败返回 None。"""
        if not self.available or not documents:
            return None
        endpoint, headers, body, doc_count = self._build_request(query, documents)
        try:
            resp = self._get_client().post(endpoint, headers=headers, json=body)
            return self._parse_response(resp, doc_count)
        except Exception as exc:  # noqa: BLE001 - 网络/超时均降级，不阻断主链路
            self.error = f"api rerank failed: {type(exc).__name__}: {exc}"[:240]
            return None

    async def ascore(self, query: str, documents: list[str]) -> list[float] | None:
        """原生异步请求 Rerank API（不阻塞 FastAPI 事件循环）。"""
        if not self.available or not documents:
            return None
        endpoint, headers, body, doc_count = self._build_request(query, documents)
        try:
            resp = await self._get_async_client().post(endpoint, headers=headers, json=body)
            return self._parse_response(resp, doc_count)
        except Exception as exc:  # noqa: BLE001 - 网络/超时均降级，不阻断主链路
            self.error = f"api rerank failed: {type(exc).__name__}: {exc}"[:240]
            return None


def get_api_reranker(
    *,
    api_key: str,
    base_url: str,
    model_name: str = DEFAULT_API_RERANK_MODEL,
    provider: str = "openai_compat",
    timeout_sec: float = 4.0,
) -> ApiCrossEncoderReranker:
    key = (
        (api_key or "").strip(),
        (base_url or "").strip().rstrip("/"),
        (model_name or DEFAULT_API_RERANK_MODEL).strip(),
        (provider or "openai_compat").strip().lower(),
        round(float(timeout_sec or 4.0), 2),
    )
    with _LOCK:
        cached = _API_CACHE.get(key)
        if cached is not None:
            return cached
        reranker = ApiCrossEncoderReranker(
            api_key=key[0],
            base_url=key[1],
            model_name=key[2],
            provider=key[3],
            timeout_sec=key[4],
        )
        _API_CACHE[key] = reranker
        return reranker


def reset_reranker_cache() -> None:
    with _LOCK:
        for inst in _API_CACHE.values():
            inst.close()
        _API_CACHE.clear()


async def aclose_reranker_clients() -> None:
    """优雅关闭全部同步/异步 Rerank HTTP 客户端连接池（供 FastAPI lifespan 停机调用）。"""
    with _LOCK:
        instances = list(_API_CACHE.values())
        _API_CACHE.clear()
    for inst in instances:
        await inst.aclose()
