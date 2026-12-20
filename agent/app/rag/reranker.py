"""交叉编码精排器：支持外部 Rerank API（SiliconFlow / 阿里云百炼 / Jina）与可选本地 CrossEncoder。

设计约束：
- 外部 `ApiCrossEncoderReranker` 支持主流 OpenAI/Cohere 风格 `/rerank` 与 DashScope `text-rerank` 接口，
  自动将相关性分数归一化到 [0, 1]；
- 本地 `CrossEncoderReranker` 兼容 fastembed.TextCrossEncoder 与 sentence-transformers；
- 缺 Key、缺库、超时或网络异常一律返回 None 并记录 error，由 retriever 自动降级回本地特征精排。
"""

from __future__ import annotations

import math
import threading
from typing import Any

import httpx

DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-base"
DEFAULT_API_RERANK_MODEL = "BAAI/bge-reranker-v2-m3"

_LOCK = threading.Lock()
_CACHE: dict[str, "CrossEncoderReranker"] = {}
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


class CrossEncoderReranker:
    """本地交叉编码器封装：score(query, docs) -> 相关性分（越高越相关）或 None（不可用）。"""

    def __init__(self, model_name: str = DEFAULT_RERANK_MODEL) -> None:
        self.model_name = model_name
        self.available = False
        self.backend = "unavailable"
        self.error: str | None = None
        self._model: Any = None
        self._kind = ""
        self._init_backend()

    def _init_backend(self) -> None:
        try:
            import fastembed

            cls = getattr(fastembed, "TextCrossEncoder", None)
            if cls is not None:
                self._model = cls(model_name=self.model_name)
                self.available = True
                self.backend = "fastembed.TextCrossEncoder"
                self._kind = "fastembed"
                return
        except Exception as exc:  # noqa: BLE001
            self.error = f"fastembed reranker: {type(exc).__name__}: {exc}"[:240]

        try:
            from sentence_transformers import CrossEncoder  # type: ignore

            self._model = CrossEncoder(self.model_name)
            self.available = True
            self.backend = "sentence_transformers.CrossEncoder"
            self._kind = "sentence_transformers"
            return
        except Exception:  # noqa: BLE001
            pass

        if not self.error:
            self.error = "no cross-encoder backend available (fastembed lacks TextCrossEncoder)"

    def score(self, query: str, documents: list[str]) -> list[float] | None:
        """返回与 documents 等长的相关性分；不可用或异常返回 None。"""
        if not self.available or self._model is None or not documents:
            return None
        try:
            if self._kind == "fastembed":
                return [float(x) for x in self._model.rerank(query, documents)]
            pairs = [[query, doc] for doc in documents]
            return [float(x) for x in self._model.predict(pairs)]
        except Exception as exc:  # noqa: BLE001
            self.available = False
            self.error = f"rerank failed: {type(exc).__name__}: {exc}"[:240]
            return None


class ApiCrossEncoderReranker:
    """外部 HTTP Rerank API 客户端（支持 SiliconFlow / Jina / Cohere 风格与百炼 DashScope）。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_name: str = DEFAULT_API_RERANK_MODEL,
        provider: str = "openai_compat",
        timeout_sec: float = 4.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").strip().rstrip("/")
        self.model_name = (model_name or DEFAULT_API_RERANK_MODEL).strip()
        self.provider = (provider or "openai_compat").strip().lower()
        self.timeout_sec = max(0.5, float(timeout_sec or 4.0))
        self._owns_client = client is None
        self._client = client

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

    def score(self, query: str, documents: list[str]) -> list[float] | None:
        """返回与 documents 等长且归一化到 [0, 1] 的相关性分；失败返回 None。"""
        if not self.available or not documents:
            return None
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

        try:
            resp = self._get_client().post(endpoint, headers=headers, json=body)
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

            aligned = [0.0] * len(docs)
            matched = 0
            for pos, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                idx = row.get("index", pos)
                val = row.get("relevance_score")
                if val is None:
                    val = row.get("score")
                if isinstance(idx, int) and 0 <= idx < len(docs) and isinstance(val, (int, float)):
                    aligned[idx] = float(val)
                    matched += 1
            if matched == 0:
                self.error = "rerank API results missing index/relevance_score"
                return None
            self.error = None
            return _normalize_rerank_scores(aligned)
        except Exception as exc:  # noqa: BLE001 - 网络/超时均降级，不阻断主链路
            self.error = f"api rerank failed: {type(exc).__name__}: {exc}"[:240]
            return None


def get_reranker(model_name: str = DEFAULT_RERANK_MODEL) -> CrossEncoderReranker:
    with _LOCK:
        cached = _CACHE.get(model_name)
        if cached is not None:
            return cached
        reranker = CrossEncoderReranker(model_name)
        _CACHE[model_name] = reranker
        return reranker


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
        _CACHE.clear()
        for inst in _API_CACHE.values():
            inst.close()
        _API_CACHE.clear()
