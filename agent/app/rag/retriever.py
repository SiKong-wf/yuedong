"""混合知识检索引擎：Markdown 结构化分块 → 纯 jieba BM25 + 外部语义向量双路召回 → RRF 融合 → 条件触发精排。

仅保留 2 个清晰生产模式（零历史包袱、无本地假向量）：
- "bm25":              纯 jieba 字段加权 Okapi BM25 稀疏检索（离线默认与外部 API 异常降级模式）
- "hybrid_api_rerank": BM25 + 外部 Embedding API（静态切片磁盘缓存，无 Query 缓存）→ RRF → 条件触发外部 Rerank API

核心设计要点：
- 前置确定性医疗/处方药意图门控（`check_out_of_scope_intent`）在任何外部 HTTP 请求前 0ms 短路拒答；
- `tokenize_lexical` 采用纯 `jieba` 精确词元 + 英文/数字（无单字补充），兼顾词法纯净度与高域外拒答率；
- 条件触发 Rerank：双路 Top-1 一致、稠密余弦领先分差充足且词法/语义均高置信时跳过外部精排省延迟；灰区/分歧强制送精排防半相关域外题漏拒；
- 提供原生异步 `asearch()` / `asearch_knowledge_chunks()`（基于 `httpx.AsyncClient` 非阻塞并发）与同步 `search()`（兼容离线评测与 MCP）；
- 超长小节按句子边界 overlap 与 Markdown 表头重复拆分子块，并支持 Small-to-Big 父上下文回捞与同父去重。
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import time
from typing import Any

import jieba

from ..config import settings
from ..workspace.sandbox import parse_frontmatter

jieba.setLogLevel(20)

# 绝对置信度权重：词覆盖率为主，原始 BM25 饱和分为辅（均为绝对量，不做池内归一化）
CONFIDENCE_COVERAGE_WEIGHT = 0.75
CONFIDENCE_BM25_WEIGHT = 0.25
BM25_SATURATION_K = 8.0

# 外部 API 条件触发 Rerank 阈值：仅当双路 Top-1 一致、稠密余弦分差明显且词法/语义均高置信时才跳过精排
API_RERANK_POOL_SIZE = 6
API_RERANK_DENSE_MARGIN = 0.04
API_RERANK_SKIP_MIN_LEXICAL_CONF = 0.62
API_RERANK_SKIP_MIN_DENSE_SIM = 0.65

CHUNK_MAX_CHARS = 1200
CHUNK_OVERLAP_CHARS = 120
PARENT_CONTEXT_MAX_CHARS = 2400

_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?:\n+|[。！？；]+|[.!?;]+(?=\s|$))")

INDEX_VERSION = "jieba-bm25:v2"
VALID_RAG_MODES: tuple[str, ...] = ("bm25", "hybrid_api_rerank")

REFUSE_THRESHOLDS: dict[str, float] = {
    "default": 0.34,
    "bm25": 0.34,
    "hybrid_api_rerank": 0.34,
}

# 确定性高危医疗/处方药意图门控：在任何检索与外部 API 请求前 0ms 短路拒答
_MEDICAL_OOS_PATTERN = re.compile(
    r"(胰岛素.{0,6}(剂量|调整|打多少|增减)|调整.{0,6}胰岛素|"
    r"降压药|退烧药|安眠药|减肥药|处方药|布洛芬|阿司匹林|奥利司他|司美格鲁肽|减脂针|"
    r"(吃|用|开)什么药|能不能吃.{0,8}(药|胶囊|片)|"
    r"(自己|自行|能不能).{0,4}停药|用药剂量|"
    r"(需要|要不要|用不用).{0,3}做?手术|自测量表)",
    re.IGNORECASE,
)


def check_out_of_scope_intent(query: str) -> str | None:
    """确定性高危意图前置拦截；命中返回 refuseReason，放行返回 None。"""
    q = (query or "").strip()
    if not q:
        return None
    if _MEDICAL_OOS_PATTERN.search(q):
        return "medical_out_of_scope"
    return None


# 中文停用词与高噪语气词（过滤后提升 BM25 区分度）
_STOPWORDS = frozenset({
    "的", "了", "吗", "呢", "啊", "吧", "呀", "么", "是", "在", "有", "和", "与", "或",
    "我", "你", "他", "她", "它", "这", "那", "会", "能", "要", "都", "也", "就", "还",
    "很", "太", "更", "最", "把", "被", "给", "对", "到", "从", "用", "怎么", "什么", "为什么",
    "可以", "需要", "一般", "通常", "如果", "建议", "注意", "比较", "一下", "一些", "一个",
})

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_RE = re.compile(r"[a-z0-9_+%]+")


@dataclass(frozen=True)
class KnowledgeChunk:
    """结构化知识切片（支持 Parent-Child 子分块与 Small-to-Big 父上下文回捞）。"""

    chunk_id: str
    source: str
    title: str
    heading: str
    content: str
    citation: str
    domain: str = ""
    parent_heading: str = ""
    parent_id: str = ""
    parent_content: str = ""


def _slugify(text: str, fallback_idx: int) -> str:
    clean = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (text or "").strip().lower()).strip("-")
    return clean[:40] if clean else f"sec-{fallback_idx}"


@lru_cache(maxsize=4096)
def _jieba_words(seg: str) -> tuple[str, ...]:
    """对一段中文做 jieba 精确切分并缓存。"""
    return tuple(w.strip() for w in jieba.lcut(seg) if w.strip())


def _ascii_tokens(lower: str) -> list[str]:
    return [word for word in _ASCII_RE.findall(lower) if word not in _STOPWORDS]


def _vector_norm(vec: list[float]) -> float:
    return math.sqrt(math.fsum(v * v for v in vec)) or 1.0


def _cosine_top_n(
    query_vec: list[float],
    doc_vecs: list[list[float]],
    doc_norms: list[float],
    top_n: int,
) -> list[tuple[int, float]]:
    q_norm = _vector_norm(query_vec)
    q_len = len(query_vec)
    scored: list[tuple[int, float]] = []
    for idx, dv in enumerate(doc_vecs):
        if len(dv) != q_len:
            continue
        sim = math.fsum(a * b for a, b in zip(query_vec, dv)) / (q_norm * doc_norms[idx])
        if sim > 0.0:
            scored.append((idx, sim))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_n]


def _normalize_mode(mode: str | None) -> str:
    cleaned = (mode or "").strip()
    if cleaned == "hybrid_api_rerank":
        return "hybrid_api_rerank"
    return "bm25"


def _resolve_threshold(mode: str, threshold: float | None) -> float:
    if threshold is not None:
        return threshold
    return REFUSE_THRESHOLDS.get(mode, REFUSE_THRESHOLDS["default"])


def _elapsed_ms(started_at: float) -> float:
    return round((time.perf_counter() - started_at) * 1000.0, 2)


def tokenize_lexical(text: str) -> list[str]:
    """中文词元化：纯 jieba 精确词元 + 英文/数字（过滤停用词，无单字补充）。"""
    lower = (text or "").lower()
    tokens = _ascii_tokens(lower)
    for seg in _CJK_RE.findall(lower):
        tokens.extend(w for w in _jieba_words(seg) if w not in _STOPWORDS)
    return tokens


def query_content_words(text: str) -> list[str]:
    """抽取用于绝对置信度计算的实词（与 tokenize_lexical 一致：jieba 实词 + 英文/数字）。"""
    return tokenize_lexical(text)


def _sentence_aligned_overlap(text: str, overlap_chars: int) -> str:
    """在句子/换行边界处截取尾部 overlap，避免把一句话从中间硬劈断。"""
    if overlap_chars <= 0 or len(text) <= overlap_chars:
        return ""

    min_keep = max(20, overlap_chars // 4)
    max_keep = int(overlap_chars * 1.5)
    window_start = len(text) - overlap_chars
    window = text[window_start:]

    for match in _SENTENCE_BOUNDARY_RE.finditer(window):
        candidate = window[match.end() :].strip()
        if len(candidate) >= min_keep:
            return candidate

    ext_start = max(0, len(text) - max_keep)
    ext_prefix = text[ext_start:window_start]
    last_boundary: int | None = None
    for match in _SENTENCE_BOUNDARY_RE.finditer(ext_prefix):
        last_boundary = ext_start + match.end()
    if last_boundary is not None:
        candidate = text[last_boundary:].strip()
        if min_keep <= len(candidate) <= max_keep:
            return candidate

    return window.strip()


def _split_markdown_table_block(
    block: str,
    header_prefix: str,
    budget: int,
) -> list[str] | None:
    """识别超长 Markdown 表格并按完整数据行拆分，每个子块自动补齐表头两行且不重复数据行。"""
    lines = block.splitlines()
    header_idx: int | None = None
    for idx in range(min(len(lines) - 2, 4)):
        if "|" in lines[idx] and _TABLE_SEP_RE.match(lines[idx + 1]):
            header_idx = idx
            break
    if header_idx is None:
        return None

    prefix_lines = [ln for ln in lines[:header_idx] if ln.strip()]
    table_header = [lines[header_idx], lines[header_idx + 1]]
    data_rows = lines[header_idx + 2 :]
    if not data_rows:
        return None

    sub_heading_lines = [ln for ln in prefix_lines if ln.lstrip().startswith("### ")]
    first_preamble = prefix_lines + table_header
    next_preamble = sub_heading_lines + table_header

    parts: list[str] = []
    cur_lines = list(first_preamble)
    cur_len = sum(len(ln) for ln in cur_lines) + max(0, len(cur_lines) - 1)
    has_data = False

    def _emit() -> None:
        nonlocal cur_lines, cur_len, has_data
        if has_data:
            parts.append(f"{header_prefix}" + "\n".join(cur_lines).strip())
        cur_lines = list(next_preamble)
        cur_len = sum(len(ln) for ln in cur_lines) + max(0, len(cur_lines) - 1)
        has_data = False

    for row in data_rows:
        row_extra = len(row) + 1
        if has_data and cur_len + row_extra > budget:
            _emit()
        cur_lines.append(row)
        cur_len += row_extra
        has_data = True

    if has_data:
        parts.append(f"{header_prefix}" + "\n".join(cur_lines).strip())
    return parts or None


def _split_long_section(
    raw_chunk: str,
    heading: str,
    *,
    max_chars: int = CHUNK_MAX_CHARS,
    overlap_chars: int = CHUNK_OVERLAP_CHARS,
) -> list[str]:
    """对超过 max_chars 的长小节按 ### / 段落 / 表格行做带句子边界重叠的子分块，避免静默截断丢尾。"""
    if len(raw_chunk) <= max_chars:
        return [raw_chunk]

    header_prefix = f"## {heading}\n"
    body = raw_chunk
    first_nl = raw_chunk.find("\n")
    if first_nl > 0 and raw_chunk[:first_nl].lstrip().startswith("#"):
        body = raw_chunk[first_nl + 1 :].strip()

    raw_blocks = [b.strip() for b in re.split(r"\n(?=(?:###\s))|\n\s*\n", body) if b.strip()]
    if not raw_blocks:
        raw_blocks = [body]

    budget = max(240, max_chars - len(header_prefix))
    parts: list[str] = []
    buf: list[str] = []
    buf_len = 0

    def _flush() -> None:
        nonlocal buf, buf_len
        if not buf:
            return
        text = "\n\n".join(buf).strip()
        if text:
            parts.append(f"{header_prefix}{text}")
        tail = _sentence_aligned_overlap(text, overlap_chars)
        buf = [tail] if tail else []
        buf_len = len(tail)

    for block in raw_blocks:
        if len(block) > budget:
            if buf:
                _flush()
            table_parts = _split_markdown_table_block(block, header_prefix, budget)
            if table_parts is not None:
                parts.extend(table_parts)
            else:
                step = max(200, budget - overlap_chars)
                for pos in range(0, len(block), step):
                    piece = block[pos : pos + budget].strip()
                    if piece:
                        parts.append(f"{header_prefix}{piece}")
            buf = []
            buf_len = 0
            continue
        extra = len(block) + (2 if buf else 0)
        if buf and buf_len + extra > budget:
            _flush()
        buf.append(block)
        buf_len += len(block) + (2 if len(buf) > 1 else 0)

    if buf and not (len(buf) == 1 and parts and parts[-1].endswith(buf[0])):
        text = "\n\n".join(buf).strip()
        if text:
            parts.append(f"{header_prefix}{text}")
    return parts or [raw_chunk[:max_chars]]


def chunk_markdown_file(path: Path) -> list[KnowledgeChunk]:
    """按 Markdown 标题层级（# / ##）结构化切分，支持可选 Frontmatter 元数据与超长小节防截断子分块。"""
    raw_text = path.read_text(encoding="utf-8")
    meta, body_text = parse_frontmatter(raw_text)
    text = body_text if meta else raw_text
    domain = str(meta.get("domain") or "").strip() if isinstance(meta, dict) else ""

    lines = text.splitlines()
    doc_title = path.stem
    for line in lines:
        if line.startswith("# "):
            doc_title = line[2:].strip()
            break

    sections = [sec.strip() for sec in text.split("\n## ") if sec.strip()]
    chunks: list[KnowledgeChunk] = []
    for idx, sec in enumerate(sections):
        if idx == 0 and sec.startswith("# ") and "\n" not in sec.strip():
            continue
        raw_chunk = sec if idx == 0 else f"## {sec}"
        first_line = raw_chunk.splitlines()[0].lstrip("#").strip()
        heading = first_line or doc_title
        slug = _slugify(heading, idx)
        citation = f"[{path.name} § {heading}]"
        parent_id = f"{path.name}#{slug}"

        sub_parts = _split_long_section(raw_chunk, heading)
        is_split = len(sub_parts) > 1
        for part_idx, part_content in enumerate(sub_parts, start=1):
            chunk_id = parent_id if part_idx == 1 else f"{parent_id}__p{part_idx}"
            chunks.append(
                KnowledgeChunk(
                    chunk_id=chunk_id,
                    source=path.name,
                    title=doc_title,
                    heading=heading,
                    content=part_content,
                    citation=citation,
                    domain=domain,
                    parent_heading=heading if is_split else "",
                    parent_id=parent_id,
                    parent_content=raw_chunk if is_split else "",
                )
            )
    return chunks


class KnowledgeRetriever:
    """双模式知识检索器：离线纯 jieba BM25 + 线上百炼真混合（条件精排 + 原生异步 HTTP）。"""

    def __init__(self, knowledge_dir: Path) -> None:
        self.knowledge_dir = knowledge_dir
        self._corpus_fingerprint = _dir_fingerprint(knowledge_dir)
        # 外部 API 路（Embedding API 静态切片磁盘缓存 + 条件触发 Rerank API）：懒加载、失败降级回 bm25
        self._api_dense_attempted = False
        self._api_dense_available = False
        self._api_dense_error: str | None = None
        self._api_cache_hit = False
        self._api_embedder: Any = None
        self._api_vectors: list[list[float]] = []
        self._api_norms: list[float] = []
        self._api_reranker_attempted = False
        self._api_reranker_available = False
        self._api_reranker_error: str | None = None
        self._api_reranker: Any = None
        self._api_init_lock: asyncio.Lock | None = None
        self._api_init_lock_loop: asyncio.AbstractEventLoop | None = None
        # 稀疏 BM25 索引
        self.chunks: list[KnowledgeChunk] = []
        self._doc_tf: list[Counter[str]] = []
        self._doc_len: list[int] = []
        self._avgdl: float = 1.0
        self._idf: dict[str, float] = {}
        self._parent_siblings: dict[str, list[int]] = {}
        self._build_index()

    def _get_api_init_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._api_init_lock is None or self._api_init_lock_loop is not loop:
            self._api_init_lock = asyncio.Lock()
            self._api_init_lock_loop = loop
        return self._api_init_lock

    def _build_index(self) -> None:
        if not self.knowledge_dir.exists():
            return
        chunks: list[KnowledgeChunk] = []
        for md_file in sorted(self.knowledge_dir.glob("*.md")):
            chunks.extend(chunk_markdown_file(md_file))
        self.chunks = chunks
        if not chunks:
            return

        # 字段加权词袋（heading x2, title x1, body x1）
        df: Counter[str] = Counter()
        doc_tf: list[Counter[str]] = []
        doc_len: list[int] = []

        for idx, ch in enumerate(chunks):
            pid = ch.parent_id or ch.chunk_id
            self._parent_siblings.setdefault(pid, []).append(idx)
            heading_toks = tokenize_lexical(ch.heading)
            title_toks = tokenize_lexical(ch.title)
            body_toks = tokenize_lexical(ch.content)

            weighted_tf: Counter[str] = Counter(body_toks)
            weighted_tf.update(title_toks)
            for tok in heading_toks:
                weighted_tf[tok] += 2

            doc_tf.append(weighted_tf)
            doc_len.append(max(1, sum(weighted_tf.values())))
            df.update(weighted_tf.keys())

        n_docs = len(chunks)
        self._doc_tf = doc_tf
        self._doc_len = doc_len
        self._avgdl = sum(doc_len) / n_docs
        self._idf = {
            tok: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for tok, freq in df.items()
        }

    def _score_bm25(self, query: str, *, k1: float = 1.5, b: float = 0.75) -> list[tuple[int, float]]:
        q_tokens = tokenize_lexical(query)
        if not q_tokens:
            return []
        q_tf = Counter(q_tokens)
        results: list[tuple[int, float]] = []
        for idx, doc_tf in enumerate(self._doc_tf):
            dl = self._doc_len[idx]
            score = 0.0
            for tok, q_cnt in q_tf.items():
                tf = doc_tf.get(tok, 0)
                if tf <= 0:
                    continue
                idf = self._idf.get(tok, 0.0)
                denom = tf + k1 * (1.0 - b + b * dl / self._avgdl)
                score += idf * (tf * (k1 + 1.0) / denom) * (1.0 + 0.15 * min(q_cnt - 1, 2))
            if score > 0.0:
                results.append((idx, score))
        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def _fuse_rrf(
        self,
        bm25_hits: list[tuple[int, float]],
        vec_hits: list[tuple[int, float]],
        *,
        k: int = 60,
        top_n: int = 10,
    ) -> list[tuple[int, float]]:
        rrf_scores: dict[int, float] = {}
        for rank, (idx, _) in enumerate(bm25_hits[:top_n], start=1):
            rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (k + rank)
        for rank, (idx, _) in enumerate(vec_hits[:top_n], start=1):
            rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (k + rank)
        return sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)

    def _confidence(
        self, query: str, top_idx: int | None, top_raw_bm25: float
    ) -> tuple[float, str, bool]:
        """绝对置信度（0~1，跨 mode 可比）：0.75*实词字长覆盖率 + 0.25*BM25 饱和分。"""
        words = query_content_words(query)
        if not words:
            return 0.0, "coverage=0.000;bm25_raw=0.000", True
        doc = self.chunks[top_idx] if top_idx is not None else None
        doc_text = f"{doc.title} {doc.heading} {doc.content}".lower() if doc else ""
        total_w = sum(len(w) for w in words)
        matched_w = sum(len(w) for w in words if w in doc_text)
        coverage = matched_w / total_w if total_w else 0.0
        bm25_sat = (
            top_raw_bm25 / (top_raw_bm25 + BM25_SATURATION_K) if top_raw_bm25 > 0 else 0.0
        )
        conf = CONFIDENCE_COVERAGE_WEIGHT * coverage + CONFIDENCE_BM25_WEIGHT * bm25_sat
        basis = f"coverage={coverage:.3f};bm25_raw={top_raw_bm25:.3f}"
        return conf, basis, (coverage <= 0.0 and top_raw_bm25 <= 0.0)

    def _corpus_embed_texts(self) -> list[str]:
        return [f"{c.title}\n{c.heading}\n{c.content}" for c in self.chunks]

    def _resolve_api_embedder(self) -> Any:
        from .embedder import get_api_embedder

        return get_api_embedder(
            api_key=settings.rag_embedding_api_key,
            base_url=settings.rag_embedding_base_url,
            model_name=settings.rag_embedding_model,
            timeout_sec=settings.rag_api_timeout_sec,
            cache_dir=settings.rag_cache_path,
        )

    def _ensure_api_dense(self) -> None:
        """同步懒加载外部 Embedding API 编码器并用磁盘缓存编码全部知识切片。"""
        if self._api_dense_attempted:
            return
        try:
            if not self.chunks:
                return
            embedder = self._resolve_api_embedder()
            self._api_embedder = embedder
            if not embedder.available:
                self._api_dense_error = embedder.error
                return
            vectors, cache_hit = embedder.embed_corpus_cached(
                self._corpus_fingerprint, self._corpus_embed_texts()
            )
            if len(vectors) != len(self.chunks):
                self._api_dense_error = embedder.error or "api embedding count mismatch"
                return
            self._api_vectors = vectors
            self._api_norms = [_vector_norm(vec) for vec in vectors]
            self._api_cache_hit = cache_hit
            self._api_dense_available = True
            self._api_dense_error = None
        finally:
            self._api_dense_attempted = True

    async def _aensure_api_dense(self) -> None:
        """异步懒加载外部 Embedding API 并编码全部知识切片（DCL 防并发惊群锁）。"""
        if self._api_dense_attempted:
            return
        async with self._get_api_init_lock():
            if self._api_dense_attempted:
                return
            try:
                if not self.chunks:
                    return
                embedder = self._resolve_api_embedder()
                self._api_embedder = embedder
                if not embedder.available:
                    self._api_dense_error = embedder.error
                    return
                if hasattr(embedder, "aembed_corpus_cached"):
                    vectors, cache_hit = await embedder.aembed_corpus_cached(
                        self._corpus_fingerprint, self._corpus_embed_texts()
                    )
                else:
                    vectors, cache_hit = embedder.embed_corpus_cached(
                        self._corpus_fingerprint, self._corpus_embed_texts()
                    )
                if len(vectors) != len(self.chunks):
                    self._api_dense_error = embedder.error or "api embedding count mismatch"
                    return
                self._api_vectors = vectors
                self._api_norms = [_vector_norm(vec) for vec in vectors]
                self._api_cache_hit = cache_hit
                self._api_dense_available = True
                self._api_dense_error = None
            finally:
                # 必须在向量与可用标志全部就绪后再发布 attempted 标记，防止 DCL 竞态
                self._api_dense_attempted = True

    def _score_api_dense(self, query: str, top_n: int = 12) -> list[tuple[int, float]]:
        """同步外部 Embedding API 稠密向量余弦召回（失败仅单次降级，不破坏已缓存切片向量）。"""
        self._ensure_api_dense()
        if not self._api_dense_available or self._api_embedder is None:
            return []
        q = self._api_embedder.embed_query(query)
        if not q:
            self._api_dense_error = self._api_embedder.error or "api query embed failed"
            return []
        self._api_dense_error = None
        return _cosine_top_n(q, self._api_vectors, self._api_norms, top_n)

    async def _ascore_api_dense(self, query: str, top_n: int = 12) -> list[tuple[int, float]]:
        """异步外部 Embedding API 稠密向量余弦召回（不阻塞事件循环）。"""
        await self._aensure_api_dense()
        if not self._api_dense_available or self._api_embedder is None:
            return []
        if hasattr(self._api_embedder, "aembed_query"):
            q = await self._api_embedder.aembed_query(query)
        else:
            q = self._api_embedder.embed_query(query)
        if not q:
            self._api_dense_error = self._api_embedder.error or "api query embed failed"
            return []
        self._api_dense_error = None
        return _cosine_top_n(q, self._api_vectors, self._api_norms, top_n)

    def _ensure_api_reranker(self) -> None:
        if self._api_reranker_attempted:
            return
        self._api_reranker_attempted = True
        from .reranker import get_api_reranker

        reranker = get_api_reranker(
            api_key=settings.rag_rerank_api_key or settings.rag_embedding_api_key,
            base_url=settings.rag_rerank_base_url or settings.rag_embedding_base_url,
            model_name=settings.rag_rerank_model,
            provider=settings.rag_rerank_provider,
            timeout_sec=settings.rag_api_timeout_sec,
        )
        self._api_reranker = reranker
        self._api_reranker_available = bool(reranker.available)
        self._api_reranker_error = reranker.error

    def _rerank_docs(self, pool: list[tuple[int, float]]) -> list[str]:
        return [f"{self.chunks[idx].heading}\n{self.chunks[idx].content}" for idx, _ in pool]

    def _should_trigger_api_rerank(
        self,
        q: str,
        bm25_hits: list[tuple[int, float]],
        dense_hits: list[tuple[int, float]],
        rrf_hits: list[tuple[int, float]],
    ) -> str | None:
        """条件触发外部 Rerank 判定；返回触发原因字符串，返回 None 表示高确信直问可跳过精排。"""
        if not rrf_hits:
            return None
        if not settings.rag_api_rerank_conditional:
            return "always"

        top1_bm25 = bm25_hits[0][0] if bm25_hits else None
        top1_dense = dense_hits[0][0] if dense_hits else None
        if top1_bm25 is None or top1_dense is None or top1_bm25 != top1_dense:
            return "top1_disagree"

        dense_margin = (dense_hits[0][1] - dense_hits[1][1]) if len(dense_hits) > 1 else 1.0
        if dense_margin < API_RERANK_DENSE_MARGIN:
            return "close_margin"

        top_idx = rrf_hits[0][0]
        bm25_map = dict(bm25_hits)
        dense_map = dict(dense_hits)
        lexical_conf, _, _ = self._confidence(q, top_idx, bm25_map.get(top_idx, 0.0))
        # 灰区置信度（如半相关域外题 ref_35）必须强制送 Cross-Encoder 精排，绝不跳过
        if lexical_conf < API_RERANK_SKIP_MIN_LEXICAL_CONF:
            return "ambiguous_confidence"

        top_dense_sim = dense_map.get(top_idx, 0.0)
        if top_dense_sim < API_RERANK_SKIP_MIN_DENSE_SIM:
            return "low_dense_sim"

        return None

    @staticmethod
    def _merge_api_rerank_hits(
        rrf_hits: list[tuple[int, float]],
        pool: list[tuple[int, float]],
        ce_scores: list[float],
    ) -> list[tuple[int, float]]:
        max_rrf = max((score for _, score in pool), default=0.0) or 1.0
        merged = sorted(
            [
                (idx, 0.35 * (float(rs) / max_rrf) + 0.65 * float(cs))
                for (idx, rs), cs in zip(pool, ce_scores)
            ],
            key=lambda x: x[1],
            reverse=True,
        )
        return merged + rrf_hits[len(pool) :]

    def _prepare_api_rrf_stage(
        self,
        q: str,
        bm25_hits: list[tuple[int, float]],
        dense_hits: list[tuple[int, float]],
        meta: dict[str, Any],
    ) -> tuple[
        list[tuple[int, float]] | None,
        str | None,
        list[tuple[int, float]],
    ]:
        """共用的 API Embedding 后处理 + RRF 融合 + 条件精排判定。

        返回 `(early_hits, trigger_reason, rrf_hits)`：
        - 若 `early_hits` 非 None，表示已降级、跳过或空候选，可直接返回；
        - 否则对 `rrf_hits[:API_RERANK_POOL_SIZE]` 发起外部 Rerank 请求。
        """
        if not self._api_dense_available or (not dense_hits and self._api_dense_error):
            # 外部 Embedding API 未配置或调用失败 → 干净降级回单路 bm25（无假向量）
            meta.update(
                {
                    "backend": "unavailable",
                    "degradedMode": "api_embed_unavailable",
                    "backendError": self._api_dense_error,
                }
            )
            return bm25_hits, None, []

        meta["backend"] = "api"
        meta["cacheHit"] = self._api_cache_hit
        meta["apiDenseScores"] = dict(dense_hits)
        rrf_hits = self._fuse_rrf(bm25_hits, dense_hits)
        if not rrf_hits:
            return rrf_hits, None, rrf_hits

        trigger = self._should_trigger_api_rerank(q, bm25_hits, dense_hits, rrf_hits)
        if trigger is None:
            meta["rerankReason"] = "skipped_high_confidence"
            meta["stageMs"]["rerank_ms"] = 0.0
            return rrf_hits, None, rrf_hits

        self._ensure_api_reranker()
        if not self._api_reranker_available or self._api_reranker is None:
            meta["degradedMode"] = "api_rerank_unavailable"
            meta["backendError"] = self._api_reranker_error
            return rrf_hits, None, rrf_hits

        return None, trigger, rrf_hits

    def _hits_hybrid_api_rerank(
        self, q: str, meta: dict[str, Any]
    ) -> tuple[
        list[tuple[int, float]],
        list[tuple[int, float]],
        list[tuple[int, float]],
        dict[int, float],
    ]:
        t0 = time.perf_counter()
        bm25_hits = self._score_bm25(q)
        meta["stageMs"]["bm25_ms"] = _elapsed_ms(t0)

        t1 = time.perf_counter()
        dense_hits = self._score_api_dense(q)
        meta["stageMs"]["dense_ms"] = _elapsed_ms(t1)

        early_hits, trigger, rrf_hits = self._prepare_api_rrf_stage(q, bm25_hits, dense_hits, meta)
        if early_hits is not None:
            return early_hits, bm25_hits, dense_hits, {}

        pool = rrf_hits[:API_RERANK_POOL_SIZE]
        docs = self._rerank_docs(pool)
        t2 = time.perf_counter()
        ce_scores = self._api_reranker.score(q, docs)
        meta["stageMs"]["rerank_ms"] = _elapsed_ms(t2)

        if ce_scores is None or len(ce_scores) != len(docs):
            meta["degradedMode"] = "api_rerank_unavailable"
            meta["backendError"] = self._api_reranker.error
            return rrf_hits, bm25_hits, dense_hits, {}

        hits = self._merge_api_rerank_hits(rrf_hits, pool, ce_scores)
        meta["rerankReason"] = trigger
        rerank_map = {idx: float(cs) for (idx, _), cs in zip(pool, ce_scores)}
        meta["apiRerankScores"] = rerank_map
        return hits, bm25_hits, dense_hits, rerank_map

    async def _ahits_hybrid_api_rerank(
        self, q: str, meta: dict[str, Any]
    ) -> tuple[
        list[tuple[int, float]],
        list[tuple[int, float]],
        list[tuple[int, float]],
        dict[int, float],
    ]:
        t0 = time.perf_counter()
        bm25_hits = self._score_bm25(q)
        meta["stageMs"]["bm25_ms"] = _elapsed_ms(t0)

        t1 = time.perf_counter()
        dense_hits = await self._ascore_api_dense(q)
        meta["stageMs"]["dense_ms"] = _elapsed_ms(t1)

        early_hits, trigger, rrf_hits = self._prepare_api_rrf_stage(q, bm25_hits, dense_hits, meta)
        if early_hits is not None:
            return early_hits, bm25_hits, dense_hits, {}

        pool = rrf_hits[:API_RERANK_POOL_SIZE]
        docs = self._rerank_docs(pool)
        t2 = time.perf_counter()
        if hasattr(self._api_reranker, "ascore"):
            ce_scores = await self._api_reranker.ascore(q, docs)
        else:
            ce_scores = self._api_reranker.score(q, docs)
        meta["stageMs"]["rerank_ms"] = _elapsed_ms(t2)

        if ce_scores is None or len(ce_scores) != len(docs):
            meta["degradedMode"] = "api_rerank_unavailable"
            meta["backendError"] = self._api_reranker.error
            return rrf_hits, bm25_hits, dense_hits, {}

        hits = self._merge_api_rerank_hits(rrf_hits, pool, ce_scores)
        meta["rerankReason"] = trigger
        rerank_map = {idx: float(cs) for (idx, _), cs in zip(pool, ce_scores)}
        meta["apiRerankScores"] = rerank_map
        return hits, bm25_hits, dense_hits, rerank_map

    def _new_meta(self) -> dict[str, Any]:
        return {
            "backend": "none",
            "degradedMode": None,
            "rerankReason": None,
            "backendError": None,
            "stageMs": {},
        }

    def _hits_for_mode(
        self, q: str, mode: str
    ) -> tuple[
        list[tuple[int, float]],
        dict[int, float],
        dict[int, float],
        dict[int, float],
        dict[str, Any],
    ]:
        meta = self._new_meta()
        if mode == "hybrid_api_rerank":
            hits, bm25_hits, dense_hits, rerank_scores = self._hits_hybrid_api_rerank(q, meta)
            return hits, dict(bm25_hits), dict(dense_hits), rerank_scores, meta

        t0 = time.perf_counter()
        bm25_hits = self._score_bm25(q)
        meta["stageMs"]["bm25_ms"] = _elapsed_ms(t0)
        return bm25_hits, dict(bm25_hits), {}, {}, meta

    async def _ahits_for_mode(
        self, q: str, mode: str
    ) -> tuple[
        list[tuple[int, float]],
        dict[int, float],
        dict[int, float],
        dict[int, float],
        dict[str, Any],
    ]:
        meta = self._new_meta()
        if mode == "hybrid_api_rerank":
            hits, bm25_hits, dense_hits, rerank_scores = await self._ahits_hybrid_api_rerank(q, meta)
            return hits, dict(bm25_hits), dict(dense_hits), rerank_scores, meta

        t0 = time.perf_counter()
        bm25_hits = self._score_bm25(q)
        meta["stageMs"]["bm25_ms"] = _elapsed_ms(t0)
        return bm25_hits, dict(bm25_hits), {}, {}, meta

    def _calibrate_confidence(
        self,
        q: str,
        top_idx: int | None,
        top_raw_bm25: float,
        meta: dict[str, Any],
    ) -> tuple[float, str, bool]:
        confidence, basis, zero_signal = self._confidence(q, top_idx, top_raw_bm25)
        if top_idx is None:
            return confidence, basis, zero_signal
        api_rerank_map = meta.get("apiRerankScores")
        if isinstance(api_rerank_map, dict) and top_idx in api_rerank_map:
            rr_val = float(api_rerank_map[top_idx])
            return 0.40 * confidence + 0.60 * rr_val, f"{basis};rerank={rr_val:.3f}", zero_signal
        api_dense_map = meta.get("apiDenseScores")
        if isinstance(api_dense_map, dict) and top_idx in api_dense_map:
            ds_val = max(0.0, min(1.0, float(api_dense_map[top_idx])))
            return 0.65 * confidence + 0.35 * ds_val, f"{basis};dense_sim={ds_val:.3f}", zero_signal
        return confidence, basis, zero_signal

    @staticmethod
    def _evaluate_refusal(
        q: str,
        top_idx: int | None,
        confidence: float,
        basis: str,
        zero_signal: bool,
        th: float,
    ) -> tuple[bool, str | None, float, str]:
        oos_reason = check_out_of_scope_intent(q)
        if oos_reason is not None:
            return (
                True,
                oos_reason,
                min(confidence, max(0.0, th - 0.15)),
                f"{basis};intent_gate={oos_reason}",
            )
        if top_idx is None:
            return True, "empty", confidence, basis
        if confidence < th:
            return True, ("low_score" if zero_signal else "low_confidence"), confidence, basis
        return False, None, confidence, basis

    def _expand_parent_context(self, idx: int) -> tuple[str, bool]:
        """Small-to-Big 父上下文回捞：命中拆分子块时返回完整父小节（超长时围绕命中子块向邻块扩展）。"""
        ch = self.chunks[idx]
        if not ch.parent_content:
            return ch.content[:CHUNK_MAX_CHARS], False
        if len(ch.parent_content) <= PARENT_CONTEXT_MAX_CHARS:
            return ch.parent_content, True

        pid = ch.parent_id or ch.chunk_id
        siblings = self._parent_siblings.get(pid) or [idx]
        try:
            pos = siblings.index(idx)
        except ValueError:
            return ch.content[:PARENT_CONTEXT_MAX_CHARS], True

        header_line = f"## {ch.heading}"

        def _strip_header(text: str) -> str:
            if text.startswith(header_line):
                return text[len(header_line) :].lstrip("\n")
            return text

        selected: list[int] = [idx]
        total_len = len(ch.content)
        left, right = pos - 1, pos + 1
        while total_len < PARENT_CONTEXT_MAX_CHARS and (left >= 0 or right < len(siblings)):
            added = False
            if left >= 0:
                body_l = _strip_header(self.chunks[siblings[left]].content)
                if total_len + len(body_l) + 2 <= PARENT_CONTEXT_MAX_CHARS:
                    selected.insert(0, siblings[left])
                    total_len += len(body_l) + 2
                    left -= 1
                    added = True
                else:
                    left = -1
            if right < len(siblings):
                body_r = _strip_header(self.chunks[siblings[right]].content)
                if total_len + len(body_r) + 2 <= PARENT_CONTEXT_MAX_CHARS:
                    selected.append(siblings[right])
                    total_len += len(body_r) + 2
                    right += 1
                    added = True
                else:
                    right = len(siblings)
            if not added:
                break

        merged_bodies = [
            self.chunks[i].content if k == 0 else _strip_header(self.chunks[i].content)
            for k, i in enumerate(selected)
        ]
        return "\n\n".join(merged_bodies)[:PARENT_CONTEXT_MAX_CHARS], True

    def _dedupe_hits_by_parent(
        self, hits: list[tuple[int, float]], top_k: int
    ) -> list[tuple[int, float]]:
        """按父小节去重：同一超长小节多个子块同时高分时保留最优子块，腾出 Top-K 名额给其他小节。"""
        selected: list[tuple[int, float]] = []
        seen_parents: set[str] = set()
        for idx, score in hits:
            ch = self.chunks[idx]
            pid = ch.parent_id or ch.chunk_id
            if pid in seen_parents:
                continue
            seen_parents.add(pid)
            selected.append((idx, score))
            if len(selected) >= top_k:
                break
        return selected

    def _format_chunk_hit(
        self,
        rank: int,
        idx: int,
        score: float,
        raw_bm25: dict[int, float],
        raw_vec: dict[int, float],
        raw_rerank: dict[int, float],
    ) -> dict[str, Any]:
        ch = self.chunks[idx]
        content, parent_expanded = self._expand_parent_context(idx)
        return {
            "rank": rank,
            "chunkId": ch.chunk_id,
            "parentId": ch.parent_id or ch.chunk_id,
            "parentExpanded": parent_expanded,
            "source": ch.source,
            "title": ch.title,
            "heading": ch.heading,
            "citation": ch.citation,
            "content": content,
            "score": round(float(score), 4),
            "kwScore": round(float(raw_bm25.get(idx, 0.0)), 4) if raw_bm25 else None,
            "vecSim": round(float(raw_vec[idx]), 4) if idx in raw_vec else None,
            "rerankScore": round(float(raw_rerank[idx]), 4) if idx in raw_rerank else None,
        }

    @staticmethod
    def _short_circuit_response(
        mode: str,
        th: float,
        *,
        refuse_reason: str,
        basis: str,
        stage_ms: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        return {
            "mode": mode,
            "backend": "none",
            "indexVersion": INDEX_VERSION,
            "degradedMode": None,
            "rerankReason": None,
            "backendError": None,
            "stageMs": stage_ms,
            "cacheHit": None,
            "shouldRefuse": True,
            "confidence": 0.0,
            "confidenceBasis": basis,
            "refuseReason": refuse_reason,
            "threshold": round(float(th), 4),
            "thresholdMode": "absolute",
            "hits": [],
            "chunks": [],
        }

    def _build_result(
        self,
        q: str,
        mode: str,
        hits: list[tuple[int, float]],
        raw_bm25: dict[int, float],
        raw_vec: dict[int, float],
        raw_rerank: dict[int, float],
        top_k: int,
        threshold: float | None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        th = _resolve_threshold(mode, threshold)
        meta = meta or {}
        top_idx = hits[0][0] if hits else None
        top_raw_bm25 = raw_bm25.get(top_idx, 0.0) if top_idx is not None else 0.0
        confidence, basis, zero_signal = self._calibrate_confidence(q, top_idx, top_raw_bm25, meta)
        should_refuse, refuse_reason, confidence, basis = self._evaluate_refusal(
            q, top_idx, confidence, basis, zero_signal, th
        )
        deduped_hits = self._dedupe_hits_by_parent(hits, top_k)
        chunks = [
            self._format_chunk_hit(rank, idx, score, raw_bm25, raw_vec, raw_rerank)
            for rank, (idx, score) in enumerate(deduped_hits, start=1)
        ]

        return {
            "mode": mode,
            "backend": meta.get("backend", "none"),
            "indexVersion": INDEX_VERSION,
            "degradedMode": meta.get("degradedMode"),
            "rerankReason": meta.get("rerankReason"),
            "backendError": meta.get("backendError"),
            "stageMs": meta.get("stageMs") or None,
            "cacheHit": meta.get("cacheHit"),
            "shouldRefuse": should_refuse,
            "confidence": round(float(confidence), 4),
            "confidenceBasis": basis,
            "refuseReason": refuse_reason,
            "threshold": round(float(th), 4),
            "thresholdMode": "absolute",
            "hits": chunks,
            "chunks": chunks,
        }

    def _preflight(
        self, query: str, mode: str, threshold: float | None
    ) -> tuple[str, str, dict[str, Any] | None]:
        """入口前置校验：规范化 mode、拦截空查询与确定性医疗意图门控（0ms 短路）。"""
        eff_mode = _normalize_mode(mode)
        q = (query or "").strip()
        th = _resolve_threshold(eff_mode, threshold)
        if not q or not self.chunks:
            return (
                q,
                eff_mode,
                self._short_circuit_response(
                    eff_mode,
                    th,
                    refuse_reason="empty",
                    basis="coverage=0.000;bm25_raw=0.000",
                ),
            )
        oos_reason = check_out_of_scope_intent(q)
        if oos_reason is not None:
            return (
                q,
                eff_mode,
                self._short_circuit_response(
                    eff_mode,
                    th,
                    refuse_reason=oos_reason,
                    basis=f"intent_gate={oos_reason}",
                    stage_ms={"intent_gate_ms": 0.0},
                ),
            )
        return q, eff_mode, None

    def search(
        self,
        query: str,
        *,
        limit: int = 3,
        mode: str = "bm25",
        threshold: float | None = None,
    ) -> dict[str, Any]:
        """同步检索知识切片（供离线评测与 MCP 工具调用）。"""
        top_k = max(1, min(int(limit or 3), 8))
        q, eff_mode, early = self._preflight(query, mode, threshold)
        if early is not None:
            return early

        hits, raw_bm25, raw_vec, raw_rerank, meta = self._hits_for_mode(q, eff_mode)
        return self._build_result(
            q, eff_mode, hits, raw_bm25, raw_vec, raw_rerank, top_k, threshold, meta
        )

    async def asearch(
        self,
        query: str,
        *,
        limit: int = 3,
        mode: str = "bm25",
        threshold: float | None = None,
    ) -> dict[str, Any]:
        """原生异步检索知识切片（外部 Embedding/Rerank 走 httpx.AsyncClient，零阻塞 FastAPI 事件循环）。"""
        top_k = max(1, min(int(limit or 3), 8))
        q, eff_mode, early = self._preflight(query, mode, threshold)
        if early is not None:
            return early

        hits, raw_bm25, raw_vec, raw_rerank, meta = await self._ahits_for_mode(q, eff_mode)
        return self._build_result(
            q, eff_mode, hits, raw_bm25, raw_vec, raw_rerank, top_k, threshold, meta
        )

    def debug_search(
        self,
        query: str,
        *,
        mode: str = "bm25",
        limit: int = 3,
        threshold: float | None = None,
        stage_size: int = 8,
    ) -> dict[str, Any]:
        """返回各阶段分数（bm25 / vector / rrf / rerank）与置信度构成，供 rag_debug 复现。"""
        eff_mode = _normalize_mode(mode)
        top_k = max(1, min(int(limit or 3), 8))
        q, eff_mode, early = self._preflight(query, eff_mode, threshold)
        if early is not None:
            early["stages"] = {"bm25": [], "vector": [], "rrf": [], "rerank": []}
            return early

        hits, raw_bm25, raw_vec, raw_rerank, meta = self._hits_for_mode(q, eff_mode)
        result = self._build_result(
            q, eff_mode, hits, raw_bm25, raw_vec, raw_rerank, top_k, threshold, meta
        )

        bm25_sorted = sorted(raw_bm25.items(), key=lambda x: x[1], reverse=True)
        vec_sorted = sorted(raw_vec.items(), key=lambda x: x[1], reverse=True)
        rrf_sorted = self._fuse_rrf(bm25_sorted, vec_sorted) if vec_sorted else []
        rerank_sorted = sorted(raw_rerank.items(), key=lambda x: x[1], reverse=True)

        def _stage(items: list[tuple[int, float]]) -> list[dict[str, Any]]:
            return [
                {
                    "rank": i,
                    "chunkId": self.chunks[idx].chunk_id,
                    "score": round(float(score), 4),
                }
                for i, (idx, score) in enumerate(items[:stage_size], start=1)
            ]

        result["stages"] = {
            "bm25": _stage(bm25_sorted),
            "vector": _stage(vec_sorted),
            "rrf": _stage(rrf_sorted),
            "rerank": _stage(rerank_sorted),
        }
        return result


_RETRIEVER_CACHE: dict[tuple[str, str], KnowledgeRetriever] = {}


def _dir_fingerprint(knowledge_dir: Path) -> str:
    if not knowledge_dir.exists():
        return "missing"
    h = hashlib.md5()
    for p in sorted(knowledge_dir.glob("*.md")):
        st = p.stat()
        h.update(f"{p.name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
    return h.hexdigest()


def get_retriever(knowledge_dir: Path) -> KnowledgeRetriever:
    """按目录内容指纹缓存检索索引，知识文件变更时自动重建。"""
    key = (str(knowledge_dir.resolve()), _dir_fingerprint(knowledge_dir))
    cached = _RETRIEVER_CACHE.get(key)
    if cached is not None:
        return cached
    resolved = key[0]
    for old_key in [k for k in _RETRIEVER_CACHE if k[0] == resolved]:
        _RETRIEVER_CACHE.pop(old_key, None)
    retriever = KnowledgeRetriever(knowledge_dir)
    _RETRIEVER_CACHE[key] = retriever
    return retriever


def search_knowledge_chunks(
    knowledge_dir: Path,
    query: str,
    *,
    limit: int = 3,
    mode: str = "bm25",
    threshold: float | None = None,
) -> dict[str, Any]:
    return get_retriever(knowledge_dir).search(
        query, limit=limit, mode=mode, threshold=threshold
    )


async def asearch_knowledge_chunks(
    knowledge_dir: Path,
    query: str,
    *,
    limit: int = 3,
    mode: str = "bm25",
    threshold: float | None = None,
) -> dict[str, Any]:
    return await get_retriever(knowledge_dir).asearch(
        query, limit=limit, mode=mode, threshold=threshold
    )
