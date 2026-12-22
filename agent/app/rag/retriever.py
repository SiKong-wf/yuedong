"""混合知识检索引擎：Markdown 结构化分块 → BM25 + 语义向量双路召回 → RRF 融合 → 交叉特征/精排。

支持 7 种检索模式，便于线上运行与离线消融评测：
- "legacy_bigram":     原版二级标题切分 + 相邻两字子串匹配（基线对照）
- "bm25":              字段加权 Okapi BM25 稀疏检索（标题/小节/正文权重分离）
- "vector":            本地 TF-IDF（可选概念投影）余弦向量检索（零依赖本地可用）
- "hybrid_rrf":        BM25 与本地向量并行召回，使用 RRF（k=60）融合排序
- "hybrid_rerank":     Hybrid RRF Top-K 召回 + 交叉特征精排过滤（默认模式）
- "hybrid_bge_rerank": BM25 + 本地 BGE 稠密向量 + 条件触发本地 CrossEncoder 精排（缺库自动降级）
- "hybrid_api_rerank": BM25 + 外部 Embedding API（磁盘缓存）+ 外部 Rerank API 精排（缺配置/超时自动降级）

核心设计要点：
- `tokenize_lexical` 采用「jieba 词元 + 单字补充」（纯 lcut 在 68 题上 R@1 反降，单字兜住域内长尾/同义错位）；
- `search()` 返回绝对置信度拒答字段 `shouldRefuse / confidence / confidenceBasis / refuseReason / threshold`，
  并前置确定性医疗/处方药意图门控（`check_out_of_scope_intent`）；
- 超长小节按子标题/段落带重叠切分（防截断丢尾）；`debug_search()` 返回各阶段分数供 `rag_debug` 复现。
"""

from __future__ import annotations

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
# 原始 BM25 饱和常数：raw / (raw + K)，K 越大需要更高的原始匹配度才能拿满
BM25_SATURATION_K = 8.0

# 本地条件精排（hybrid_bge_rerank）：两路 top1 不一致或 top1-top2 分差小于阈值时，对前 RERANK_POOL_SIZE 条打分；
# 外部 API 模式（hybrid_api_rerank）直接对前 API_RERANK_POOL_SIZE 条调用远端 Rerank API
RERANK_MARGIN_THRESHOLD = 0.05
RERANK_POOL_SIZE = 5
API_RERANK_POOL_SIZE = 6
CHUNK_MAX_CHARS = 1200
CHUNK_OVERLAP_CHARS = 120

INDEX_VERSION = "jieba-single-bm25:v1"

# 拒答阈值按 mode 标定（绝对 confidence 口径；2026-12-20 在 68 内域题 + 40 域外 + 10 边界题上扫阈，
# 0.34 时 bm25 域外拒答 90% / 边界误拒 10% / 内域误拒 0%，hybrid_rerank 域外 92.5% / 边界 10% / 内域 2.9%）
REFUSE_THRESHOLDS: dict[str, float] = {
    "default": 0.34,
    "legacy_bigram": 0.34,
    "bm25": 0.34,
    "vector": 0.34,
    "hybrid_rrf": 0.34,
    "hybrid_rerank": 0.34,
    "hybrid_bge_rerank": 0.34,
    "hybrid_api_rerank": 0.34,
}

# 确定性高危医疗/处方药意图门控：防止词面重叠（如“糖尿病+胰岛素”）击穿词法置信度阈值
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

# 中文停用词与高噪语气词（过滤后显著提升 BM25 / 精排区分度）
_STOPWORDS = frozenset({
    "的", "了", "吗", "呢", "啊", "吧", "呀", "么", "是", "在", "有", "和", "与", "或",
    "我", "你", "他", "她", "它", "这", "那", "会", "能", "要", "都", "也", "就", "还",
    "很", "太", "更", "最", "把", "被", "给", "对", "到", "从", "用", "怎么", "什么", "为什么",
    "可以", "需要", "一般", "通常", "如果", "建议", "注意", "比较", "一下", "一些", "一个",
})

# 可选领域概念词典（默认关闭 rag_use_concepts=False，扩库后易伤召回；保留用于离线消融对照）
DOMAIN_CONCEPTS: dict[str, tuple[str, ...]] = {
    "concept:points_rule": ("积分", "计分", "算分", "攒分", "加分", "多少分", "几分", "10分钟", "十分钟", "满10"),
    "concept:points_cap": ("上限", "封顶", "最多", "100分", "一百分", "日上限", "不涨", "没涨", "不入账", "6小时"),
    "concept:points_delay": ("延迟", "异步", "没涨", "没到账", "几秒", "刷新", "消息队列"),
    "concept:sign_in": ("签到", "连签", "连续签到", "7天", "14天", "28天", "跨月", "归1", "断不断", "清零", "里程碑"),
    "concept:leaderboard": ("排行榜", "榜单", "赛季榜", "排名", "名次", "没有我", "看不到我", "前十"),
    "concept:record_delete": ("删除", "删掉", "写错", "填错", "记错", "冲正", "扣回", "退还额度"),
    "concept:coupon_rule": ("优惠券", "领券", "立减", "折扣", "打折", "8折", "满减", "叠加", "怎么用", "最低实付", "省钱", "划算"),
    "concept:seckill": ("秒杀", "抢购", "排队", "queuing", "created", "failed", "冷却", "2秒", "限流", "限购"),
    "concept:order_timeout": ("超时", "自动关单", "自动取消", "多久取消", "15分钟", "30分钟", "未支付", "退库", "退券", "模拟支付"),
    "concept:ai_boundary": ("ai教练", "能做什么", "权限", "确认卡", "轻写", "敏感", "不替代医生"),
    "concept:knee_pain": ("膝盖", "跑步膝", "髌骨", "髂胫束", "深蹲", "跳绳", "膝痛", "膝关节", "上下楼"),
    "concept:shin_splint": ("小腿", "胫骨", "夹板", "前侧痛", "酸胀", "薄底"),
    "concept:ankle_sprain": ("崴脚", "扭伤", "脚踝", "踝关节", "护踝", "韧带", "肿胀"),
    "concept:lower_back": ("腰", "腰椎", "下背", "硬拉", "仰卧起坐", "死虫", "鸟狗", "久坐"),
    "concept:red_flag": ("就医", "医院", "红旗", "胸闷", "胸痛", "头晕", "黑矇", "心悸", "麻木", "放射痛", "剧烈刺痛", "积液"),
    "concept:pre_workout_food": ("训前", "运动前", "跑前", "吃什么", "空腹", "香蕉", "燕麦", "碳水"),
    "concept:hydration_cramp": ("补水", "喝水", "出汗", "抽筋", "痉挛", "电解质", "盐丸", "钠", "钾"),
    "concept:post_workout_protein": ("练后", "训练后", "运动后", "蛋白质", "恢复窗口", "糖原", "鸡胸", "鸡蛋", "乳清"),
    "concept:fat_loss": ("减脂", "减肥", "瘦身", "热量缺口", "节食", "反弹", "保肌", "基础代谢"),
    "concept:sleep_recovery": ("睡眠", "熬夜", "超量恢复", "过度训练", "静息心率", "休息"),
    "concept:shoe_type": ("跑鞋", "缓震", "碳板", "支撑", "扁平足", "外翻", "大体重", "主力鞋"),
    "concept:shoe_size": ("尺码", "鞋码", "码数", "买多大", "大半码", "大一码", "顶头", "宽楦", "黑趾甲", "水泡"),
    "concept:gear_small": ("护膝", "筋膜枪", "瑜伽垫", "哑铃", "器械", "击打关节", "防滑"),
    "concept:training_principle": ("循序渐进", "10%", "跑量", "热身", "拉伸", "放松", "交替训练", "新手", "一周示例", "周课表"),
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_RE = re.compile(r"[a-z0-9_+%]+")


@dataclass(frozen=True)
class KnowledgeChunk:
    """结构化知识切片。"""

    chunk_id: str
    source: str
    title: str
    heading: str
    content: str
    citation: str
    domain: str = ""
    parent_heading: str = ""


def _slugify(text: str, fallback_idx: int) -> str:
    clean = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (text or "").strip().lower()).strip("-")
    return clean[:40] if clean else f"sec-{fallback_idx}"


@lru_cache(maxsize=4096)
def _jieba_words(seg: str) -> tuple[str, ...]:
    """对一段中文做 jieba 精确切分并缓存（同一文本在召回/置信度计算中会重复切）。"""
    return tuple(w.strip() for w in jieba.lcut(seg) if w.strip())


def tokenize_lexical(text: str) -> list[str]:
    """中文词元化（RAG P0）：jieba 词元 + 单字补充（过滤停用词）。

    必须保留单字补充：纯 jieba lcut 在 68 题集上 R@1 反降（域内词被切开、丢单字匹配）。
    """
    lower = (text or "").lower()
    tokens: list[str] = []
    for word in _ASCII_RE.findall(lower):
        if word not in _STOPWORDS:
            tokens.append(word)
    for seg in _CJK_RE.findall(lower):
        for w in _jieba_words(seg):
            if w not in _STOPWORDS:
                tokens.append(w)
        for ch in seg:
            if ch not in _STOPWORDS:
                tokens.append(ch)
    return tokens


def tokenize_bigram(text: str) -> list[str]:
    """旧版 2-gram 词元化（保留作消融对照与回归基线）。"""
    lower = (text or "").lower()
    tokens: list[str] = []
    for word in _ASCII_RE.findall(lower):
        if len(word) >= 1 and word not in _STOPWORDS:
            tokens.append(word)
    for seg in _CJK_RE.findall(lower):
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _STOPWORDS:
                tokens.append(bg)
        for ch in seg:
            if ch not in _STOPWORDS:
                tokens.append(ch)
    return tokens


def query_content_words(text: str) -> list[str]:
    """抽取用于绝对置信度计算的实词（jieba 词元 + 英文/数字，不含单字兜底与停用词）。"""
    lower = (text or "").lower()
    words: list[str] = []
    for w in _ASCII_RE.findall(lower):
        if w not in _STOPWORDS:
            words.append(w)
    for seg in _CJK_RE.findall(lower):
        for w in _jieba_words(seg):
            if w not in _STOPWORDS:
                words.append(w)
    return words


def extract_concepts(text: str) -> list[str]:
    """提取命中的领域语义概念标签（同义改写/口语归一化）。"""
    lower = (text or "").lower()
    matched: list[str] = []
    for concept, triggers in DOMAIN_CONCEPTS.items():
        hits = sum(1 for kw in triggers if kw in lower)
        if hits > 0:
            # 命中次数越多概念权重越高（封顶 3 次避免过度主导）
            matched.extend([concept] * min(hits, 3))
    return matched


def _split_long_section(
    raw_chunk: str,
    heading: str,
    *,
    max_chars: int = CHUNK_MAX_CHARS,
    overlap_chars: int = CHUNK_OVERLAP_CHARS,
) -> list[str]:
    """对超过 max_chars 的长小节按 ### / 段落做带重叠的子分块，避免静默截断丢尾。"""
    if len(raw_chunk) <= max_chars:
        return [raw_chunk]

    header_prefix = f"## {heading}\n"
    body = raw_chunk
    first_nl = raw_chunk.find("\n")
    if first_nl > 0 and raw_chunk[:first_nl].lstrip().startswith("#"):
        body = raw_chunk[first_nl + 1 :].strip()

    # 优先按三级标题/空行切为自然段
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
        # 保留尾部 overlap 作为下一子块前导上下文
        tail = text[-overlap_chars:].strip() if overlap_chars > 0 and len(text) > overlap_chars else ""
        buf = [tail] if tail else []
        buf_len = len(tail)

    for block in raw_blocks:
        if len(block) > budget:
            if buf:
                _flush()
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
            # 纯文档大标题首段跳过，避免产生空壳切片
            continue
        raw_chunk = sec if idx == 0 else f"## {sec}"
        first_line = raw_chunk.splitlines()[0].lstrip("#").strip()
        heading = first_line or doc_title
        slug = _slugify(heading, idx)
        citation = f"[{path.name} § {heading}]"

        sub_parts = _split_long_section(raw_chunk, heading)
        for part_idx, part_content in enumerate(sub_parts, start=1):
            chunk_id = (
                f"{path.name}#{slug}"
                if part_idx == 1
                else f"{path.name}#{slug}__p{part_idx}"
            )
            chunks.append(
                KnowledgeChunk(
                    chunk_id=chunk_id,
                    source=path.name,
                    title=doc_title,
                    heading=heading,
                    content=part_content,
                    citation=citation,
                    domain=domain,
                    parent_heading=heading if len(sub_parts) > 1 else "",
                )
            )
    return chunks


class KnowledgeRetriever:
    """多策略混合知识检索器（支持消融对照与毫秒级本地缓存）。"""

    def __init__(self, knowledge_dir: Path, *, use_concepts: bool = True) -> None:
        self.knowledge_dir = knowledge_dir
        self.use_concepts = use_concepts
        self._corpus_fingerprint = _dir_fingerprint(knowledge_dir)
        # 本地可选路（fastembed BGE / 本地精排）：懒加载、失败降级
        self._dense_attempted = False
        self._dense_available = False
        self._dense_error: str | None = None
        self._embedder: Any = None
        self._bge_vectors: list[list[float]] = []
        self._bge_norms: list[float] = []
        self._reranker_attempted = False
        self._reranker_available = False
        self._reranker_error: str | None = None
        self._reranker: Any = None
        # 外部 API 可选路（Embedding API 磁盘缓存 + Rerank API）：懒加载、失败降级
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
        # 稀疏 BM25 与本地 TF-IDF 向量索引（字段独立，避免跨模式 norm 覆盖）
        self.chunks: list[KnowledgeChunk] = []
        self._doc_tf: list[Counter[str]] = []
        self._doc_len: list[int] = []
        self._avgdl: float = 1.0
        self._idf: dict[str, float] = {}
        self._tfidf_vecs: list[dict[str, float]] = []
        self._tfidf_norms: list[float] = []
        self._heading_tokens: list[set[str]] = []
        self._heading_concepts: list[set[str]] = []
        self._chunk_concepts: list[set[str]] = []
        self._build_index()

    def _concepts(self, text: str) -> list[str]:
        """领域概念标签；`use_concepts=False` 时关闭，用于跑「去词典诚实基线」。"""
        return extract_concepts(text) if self.use_concepts else []

    def _build_index(self) -> None:
        if not self.knowledge_dir.exists():
            return
        chunks: list[KnowledgeChunk] = []
        for md_file in sorted(self.knowledge_dir.glob("*.md")):
            chunks.extend(chunk_markdown_file(md_file))
        self.chunks = chunks
        if not chunks:
            return

        # 1. BM25 稀疏索引（字段加权：heading x2, title x1, body x1）
        df: Counter[str] = Counter()
        doc_tf: list[Counter[str]] = []
        doc_len: list[int] = []

        # 2. 语义向量索引（lexical TF-IDF + 领域概念空间高权投影）
        sem_df: Counter[str] = Counter()
        sem_tfs: list[Counter[str]] = []

        for ch in chunks:
            heading_toks = tokenize_lexical(ch.heading)
            title_toks = tokenize_lexical(ch.title)
            body_toks = tokenize_lexical(ch.content)

            weighted_tf: Counter[str] = Counter()
            for tok in body_toks:
                weighted_tf[tok] += 1
            for tok in heading_toks:
                weighted_tf[tok] += 2
            for tok in title_toks:
                weighted_tf[tok] += 1

            doc_tf.append(weighted_tf)
            doc_len.append(max(1, sum(weighted_tf.values())))
            for tok in weighted_tf:
                df[tok] += 1

            # 语义向量特征：词元 + 领域概念标签（仅小节标题概念高权，避免同文件大标题污染所有切片）
            sem_tf: Counter[str] = Counter(weighted_tf)
            h_concepts = self._concepts(ch.heading)
            b_concepts = self._concepts(ch.content)
            for c in b_concepts:
                sem_tf[c] += 4
            for c in h_concepts:
                sem_tf[c] += 6
            sem_tfs.append(sem_tf)
            for feat in sem_tf:
                sem_df[feat] += 1

            self._heading_tokens.append(set(heading_toks))
            self._heading_concepts.append(set(h_concepts))
            self._chunk_concepts.append(set(h_concepts) | set(b_concepts))

        n_docs = len(chunks)
        self._doc_tf = doc_tf
        self._doc_len = doc_len
        self._avgdl = sum(doc_len) / n_docs
        self._idf = {
            tok: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for tok, freq in df.items()
        }

        sem_idf = {
            feat: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0
            for feat, freq in sem_df.items()
        }
        self._sem_idf = sem_idf

        dense_vecs: list[dict[str, float]] = []
        dense_norms: list[float] = []
        for stf in sem_tfs:
            vec: dict[str, float] = {}
            norm_sq = 0.0
            for feat, cnt in stf.items():
                weight = (1.0 + math.log(cnt)) * sem_idf.get(feat, 1.0)
                if feat.startswith("concept:"):
                    weight *= 1.8
                vec[feat] = weight
                norm_sq += weight * weight
            dense_vecs.append(vec)
            dense_norms.append(math.sqrt(norm_sq) if norm_sq > 0 else 1.0)

        self._tfidf_vecs = dense_vecs
        self._tfidf_norms = dense_norms

    def _score_legacy_bigram(self, query: str) -> list[tuple[int, float]]:
        """精确复现原版 2-gram 子串匹配逻辑，作为消融基线。"""
        q = (query or "").strip().lower()
        if not q:
            return []
        bigrams = {q[i : i + 2] for i in range(max(0, len(q) - 1)) if not q[i : i + 2].isspace()}
        results: list[tuple[int, float]] = []
        for idx, ch in enumerate(self.chunks):
            lower_chunk = ch.content.lower()
            if q in lower_chunk:
                score = 2.0
            elif bigrams:
                hits = sum(1 for bg in bigrams if bg in lower_chunk)
                score = hits / len(bigrams)
            else:
                score = 0.0
            if score >= 0.15:
                results.append((idx, score))
        results.sort(key=lambda x: x[1], reverse=True)
        return results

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

    def _score_vector(self, query: str) -> list[tuple[int, float]]:
        q_toks = tokenize_lexical(query)
        q_concepts = self._concepts(query)
        if not q_toks and not q_concepts:
            return []
        q_tf: Counter[str] = Counter(q_toks)
        for c in q_concepts:
            q_tf[c] += 5
        q_vec: dict[str, float] = {}
        q_norm_sq = 0.0
        for feat, cnt in q_tf.items():
            weight = (1.0 + math.log(cnt)) * self._sem_idf.get(feat, 1.2)
            if feat.startswith("concept:"):
                weight *= 2.0
            q_vec[feat] = weight
            q_norm_sq += weight * weight
        q_norm = math.sqrt(q_norm_sq) if q_norm_sq > 0 else 1.0

        results: list[tuple[int, float]] = []
        for idx, d_vec in enumerate(self._tfidf_vecs):
            dot = sum(w * d_vec.get(f, 0.0) for f, w in q_vec.items())
            if dot > 0:
                sim = dot / (q_norm * self._tfidf_norms[idx])
                if sim >= 0.04:
                    results.append((idx, sim))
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
        fused = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
        return fused

    def _rerank(
        self,
        query: str,
        candidates: list[tuple[int, float]],
        *,
        bm25_scores: dict[int, float] | None = None,
        vec_scores: dict[int, float] | None = None,
        pool_size: int = 8,
    ) -> list[tuple[int, float]]:
        """交叉特征精排：融合 RRF、稀疏/语义置信度、小节标题对齐、概念/词元覆盖率与精确短语命中。"""
        if not candidates:
            return []
        pool = candidates[:pool_size]
        max_rrf = max(score for _, score in pool) or 1.0
        bmap = bm25_scores or {}
        vmap = vec_scores or {}
        max_bm25 = max((bmap.get(idx, 0.0) for idx, _ in pool), default=0.0) or 1.0
        max_vec = max((vmap.get(idx, 0.0) for idx, _ in pool), default=0.0) or 1.0

        q_lower = (query or "").strip().lower()
        q_tokens = set(tokenize_lexical(query))
        q_concepts = set(self._concepts(query))
        q_core_tokens = {t for t in q_tokens if len(t) >= 2} or q_tokens

        reranked: list[tuple[int, float]] = []
        for idx, rrf_score in pool:
            ch = self.chunks[idx]
            rrf_norm = rrf_score / max_rrf
            bm25_norm = bmap.get(idx, 0.0) / max_bm25
            vec_norm = vmap.get(idx, 0.0) / max_vec

            h_toks = self._heading_tokens[idx]
            h_concepts = self._heading_concepts[idx]
            tok_h_overlap = len(q_core_tokens & h_toks) / max(1, len(q_core_tokens)) if q_core_tokens else 0.0
            con_h_overlap = len(q_concepts & h_concepts) / max(1, len(q_concepts)) if q_concepts else 0.0
            heading_align = max(tok_h_overlap, con_h_overlap)

            doc_toks = set(self._doc_tf[idx].keys())
            doc_concepts = self._chunk_concepts[idx]
            tok_cov = len(q_core_tokens & doc_toks) / max(1, len(q_core_tokens)) if q_core_tokens else 0.0
            con_cov = len(q_concepts & doc_concepts) / max(1, len(q_concepts)) if q_concepts else 0.0
            coverage = (0.45 * tok_cov + 0.55 * con_cov) if q_concepts else tok_cov

            lower_content = ch.content.lower()
            exact_bonus = 1.0 if (len(q_lower) >= 2 and q_lower in lower_content) else 0.0

            final_score = (
                0.35 * rrf_norm
                + 0.25 * bm25_norm
                + 0.15 * vec_norm
                + 0.12 * heading_align
                + 0.08 * coverage
                + 0.05 * exact_bonus
            )
            if final_score >= 0.12:
                reranked.append((idx, final_score))

        reranked.sort(key=lambda x: x[1], reverse=True)
        return reranked

    def _confidence(
        self, query: str, top_idx: int | None, top_raw_bm25: float
    ) -> tuple[float, str, bool]:
        """绝对置信度（0~1，跨 mode 可比）：0.75*实词覆盖率 + 0.25*BM25 饱和分。

        返回 (confidence, basis, zero_signal)。覆盖率=query 实词（按字长加权）在 top1 切片
        （标题+小节+正文）中出现的比例；BM25 为未归一化原始分。二者都不做池内 max 归一化。
        """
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

    def _ensure_dense(self) -> None:
        """懒加载 BGE 向量并为所有切片编码；缺库/失败标 unavailable。"""
        if self._dense_attempted:
            return
        self._dense_attempted = True
        if not self.chunks:
            return
        from .embedder import get_embedder

        embedder = get_embedder()
        self._embedder = embedder
        if not embedder.available:
            self._dense_error = embedder.error
            return
        texts = [f"{c.title} {c.heading} {c.content}" for c in self.chunks]
        vectors = embedder.embed(texts)
        if len(vectors) != len(self.chunks):
            self._dense_error = embedder.error or "embedding count mismatch"
            return
        self._bge_vectors = vectors
        self._bge_norms = [
            math.sqrt(math.fsum(v * v for v in vec)) or 1.0 for vec in vectors
        ]
        self._dense_available = True

    def _score_dense(self, query: str, top_n: int = 12) -> list[tuple[int, float]]:
        """本地 BGE 稠密向量余弦召回（使用绝对余弦值，无池内归一化）。"""
        self._ensure_dense()
        if not self._dense_available or self._embedder is None:
            return []
        qv = self._embedder.embed([query])
        if not qv:
            self._dense_available = False
            self._dense_error = self._embedder.error or "query embed failed"
            return []
        q = qv[0]
        q_norm = math.sqrt(math.fsum(v * v for v in q)) or 1.0
        scored: list[tuple[int, float]] = []
        for idx, dv in enumerate(self._bge_vectors):
            sim = math.fsum(a * b for a, b in zip(q, dv)) / (q_norm * self._bge_norms[idx])
            if sim > 0.0:
                scored.append((idx, sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_n]

    def _ensure_api_dense(self) -> None:
        """懒加载外部 Embedding API 编码器并用磁盘缓存编码全部知识切片。"""
        if self._api_dense_attempted:
            return
        self._api_dense_attempted = True
        if not self.chunks:
            return
        from .embedder import get_api_embedder

        embedder = get_api_embedder(
            api_key=settings.rag_embedding_api_key,
            base_url=settings.rag_embedding_base_url,
            model_name=settings.rag_embedding_model,
            timeout_sec=settings.rag_api_timeout_sec,
            cache_dir=settings.rag_cache_path,
        )
        self._api_embedder = embedder
        if not embedder.available:
            self._api_dense_error = embedder.error
            return
        texts = [f"{c.title}\n{c.heading}\n{c.content}" for c in self.chunks]
        vectors, cache_hit = embedder.embed_corpus_cached(self._corpus_fingerprint, texts)
        if len(vectors) != len(self.chunks):
            self._api_dense_error = embedder.error or "api embedding count mismatch"
            return
        self._api_vectors = vectors
        self._api_norms = [
            math.sqrt(math.fsum(v * v for v in vec)) or 1.0 for vec in vectors
        ]
        self._api_cache_hit = cache_hit
        self._api_dense_available = True
        self._api_dense_error = None

    def _score_api_dense(self, query: str, top_n: int = 12) -> list[tuple[int, float]]:
        """外部 Embedding API 稠密向量余弦召回（失败仅单次降级，不破坏已缓存切片向量）。"""
        self._ensure_api_dense()
        if not self._api_dense_available or self._api_embedder is None:
            return []
        q = self._api_embedder.embed_query(query)
        if not q:
            self._api_dense_error = self._api_embedder.error or "api query embed failed"
            return []
        self._api_dense_error = None
        q_norm = math.sqrt(math.fsum(v * v for v in q)) or 1.0
        scored: list[tuple[int, float]] = []
        for idx, dv in enumerate(self._api_vectors):
            if len(dv) != len(q):
                continue
            sim = math.fsum(a * b for a, b in zip(q, dv)) / (q_norm * self._api_norms[idx])
            if sim > 0.0:
                scored.append((idx, sim))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_n]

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

    def _ensure_reranker(self) -> None:
        if self._reranker_attempted:
            return
        self._reranker_attempted = True
        from .reranker import get_reranker

        reranker = get_reranker()
        self._reranker = reranker
        self._reranker_available = bool(reranker.available)
        self._reranker_error = reranker.error

    def _hits_for_mode(
        self, q: str, mode: str
    ) -> tuple[
        list[tuple[int, float]],
        dict[int, float],
        dict[int, float],
        dict[int, float],
        dict[str, Any],
    ]:
        """按 mode 计算排序结果与各阶段中间分（raw bm25 / raw vector / fused rerank）+ 元数据。"""
        bm25_hits: list[tuple[int, float]] = []
        vec_hits: list[tuple[int, float]] = []
        rrf_hits: list[tuple[int, float]] = []
        rerank_hits: list[tuple[int, float]] = []
        meta: dict[str, Any] = {
            "backend": "none",
            "degradedMode": None,
            "rerankReason": None,
            "backendError": None,
            "stageMs": {},
        }

        if mode == "legacy_bigram":
            hits = self._score_legacy_bigram(q)
            bm25_hits = self._score_bm25(q)
        elif mode == "bm25":
            t0 = time.perf_counter()
            bm25_hits = self._score_bm25(q)
            meta["stageMs"]["bm25_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            hits = bm25_hits
        elif mode == "vector":
            vec_hits = self._score_vector(q)
            hits = vec_hits
            bm25_hits = self._score_bm25(q)
        elif mode == "hybrid_rrf":
            bm25_hits = self._score_bm25(q)
            vec_hits = self._score_vector(q)
            rrf_hits = self._fuse_rrf(bm25_hits, vec_hits)
            hits = rrf_hits
        elif mode == "hybrid_api_rerank":
            t0 = time.perf_counter()
            bm25_hits = self._score_bm25(q)
            meta["stageMs"]["bm25_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

            t1 = time.perf_counter()
            dense_hits = self._score_api_dense(q)
            meta["stageMs"]["dense_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)

            if not self._api_dense_available or (not dense_hits and self._api_dense_error):
                # 外部 Embedding API 未配置或调用失败 → 优雅降级为本地 hybrid_rerank（BM25 + TF-IDF）
                meta.update(
                    {
                        "backend": "unavailable",
                        "degradedMode": "api_embed_unavailable",
                        "backendError": self._api_dense_error,
                    }
                )
                vec_hits = self._score_vector(q)
                rrf_hits = self._fuse_rrf(bm25_hits, vec_hits)
                rerank_hits = self._rerank(
                    q,
                    rrf_hits,
                    bm25_scores=dict(bm25_hits),
                    vec_scores=dict(vec_hits),
                )
                hits = rerank_hits
            else:
                vec_hits = dense_hits
                meta["backend"] = "api"
                meta["cacheHit"] = self._api_cache_hit
                rrf_hits = self._fuse_rrf(bm25_hits, dense_hits)
                base = self._rerank(
                    q,
                    rrf_hits,
                    bm25_scores=dict(bm25_hits),
                    vec_scores=dict(dense_hits),
                )
                hits = base
                rerank_hits = dict(base)
                self._ensure_api_reranker()
                if not self._api_reranker_available or self._api_reranker is None:
                    meta["degradedMode"] = "api_rerank_unavailable"
                    meta["backendError"] = self._api_reranker_error
                elif base:
                    pool = base[:API_RERANK_POOL_SIZE]
                    docs = [
                        f"{self.chunks[idx].heading}\n{self.chunks[idx].content}"
                        for idx, _ in pool
                    ]
                    t2 = time.perf_counter()
                    ce_scores = self._api_reranker.score(q, docs)
                    meta["stageMs"]["rerank_ms"] = round((time.perf_counter() - t2) * 1000.0, 2)
                    if ce_scores is not None and len(ce_scores) == len(docs):
                        api_rerank_map = {
                            idx: float(cs) for (idx, _), cs in zip(pool, ce_scores)
                        }
                        merged = sorted(
                            [
                                (idx, 0.35 * float(bs) + 0.65 * float(cs))
                                for (idx, bs), cs in zip(pool, ce_scores)
                            ],
                            key=lambda x: x[1],
                            reverse=True,
                        )
                        hits = merged + base[len(pool) :]
                        rerank_hits = dict(hits)
                        meta["rerankReason"] = "api_rerank"
                        meta["apiRerankScores"] = api_rerank_map
                        meta["apiDenseScores"] = dict(dense_hits)
                    else:
                        meta["degradedMode"] = "api_rerank_unavailable"
                        meta["backendError"] = self._api_reranker.error
                        meta["apiDenseScores"] = dict(dense_hits)
        elif mode == "hybrid_bge_rerank":
            bm25_hits = self._score_bm25(q)
            dense_hits = self._score_dense(q)
            if not self._dense_available:
                # 向量不可用 → 降级为关键词 + 旧语义特征路径
                meta.update(
                    {
                        "backend": "unavailable",
                        "degradedMode": "keyword_only",
                        "backendError": self._dense_error,
                    }
                )
                vec_hits = self._score_vector(q)
                rrf_hits = self._fuse_rrf(bm25_hits, vec_hits)
                rerank_hits = self._rerank(
                    q,
                    rrf_hits,
                    bm25_scores=dict(bm25_hits),
                    vec_scores=dict(vec_hits),
                )
                hits = rerank_hits
            else:
                vec_hits = dense_hits
                meta["backend"] = "fastembed"
                rrf_hits = self._fuse_rrf(bm25_hits, dense_hits)
                base = self._rerank(
                    q,
                    rrf_hits,
                    bm25_scores=dict(bm25_hits),
                    vec_scores=dict(dense_hits),
                )
                hits = base
                rerank_hits = dict(base)
                self._ensure_reranker()
                if not self._reranker_available:
                    meta["degradedMode"] = "reranker_unavailable"
                    meta["backendError"] = self._reranker_error
                elif base:
                    top1_bm25 = bm25_hits[0][0] if bm25_hits else None
                    top1_dense = dense_hits[0][0] if dense_hits else None
                    margin = (base[0][1] - base[1][1]) if len(base) > 1 else 1.0
                    trigger: str | None = None
                    if top1_bm25 != top1_dense:
                        trigger = "top1_disagree"
                    elif margin < RERANK_MARGIN_THRESHOLD:
                        trigger = "close_margin"
                    if trigger:
                        pool = base[:RERANK_POOL_SIZE]
                        docs = [
                            f"{self.chunks[idx].heading}\n{self.chunks[idx].content}"
                            for idx, _ in pool
                        ]
                        ce_scores = self._reranker.score(q, docs)
                        if ce_scores is not None and len(ce_scores) == len(docs):
                            ce_max = max(ce_scores) or 1.0
                            merged = sorted(
                                [
                                    (
                                        idx,
                                        0.5 * float(bs) + 0.5 * (float(cs) / ce_max),
                                    )
                                    for (idx, bs), cs in zip(pool, ce_scores)
                                ],
                                key=lambda x: x[1],
                                reverse=True,
                            )
                            hits = merged + base[len(pool) :]
                            rerank_hits = dict(hits)
                            meta["rerankReason"] = trigger
                        else:
                            meta["degradedMode"] = "reranker_error"
                            meta["backendError"] = self._reranker_error
        else:
            bm25_hits = self._score_bm25(q)
            vec_hits = self._score_vector(q)
            rrf_hits = self._fuse_rrf(bm25_hits, vec_hits)
            rerank_hits = self._rerank(
                q,
                rrf_hits,
                bm25_scores=dict(bm25_hits),
                vec_scores=dict(vec_hits),
            )
            hits = rerank_hits

        return hits, dict(bm25_hits), dict(vec_hits), dict(rerank_hits), meta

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
        th = threshold if threshold is not None else REFUSE_THRESHOLDS.get(
            mode, REFUSE_THRESHOLDS["default"]
        )
        meta = meta or {}
        top_idx = hits[0][0] if hits else None
        top_raw_bm25 = raw_bm25.get(top_idx, 0.0) if top_idx is not None else 0.0
        confidence, basis, zero_signal = self._confidence(q, top_idx, top_raw_bm25)

        # 外部 API 模式拿到真实稠密余弦 / 交叉编码分时，将其融入绝对置信度校准（压制半相关词面欺骗）
        api_rerank_map = meta.get("apiRerankScores") if isinstance(meta.get("apiRerankScores"), dict) else None
        api_dense_map = meta.get("apiDenseScores") if isinstance(meta.get("apiDenseScores"), dict) else None
        if top_idx is not None and api_rerank_map and top_idx in api_rerank_map:
            rr_val = float(api_rerank_map[top_idx])
            confidence = 0.40 * confidence + 0.60 * rr_val
            basis = f"{basis};rerank={rr_val:.3f}"
        elif top_idx is not None and api_dense_map and top_idx in api_dense_map:
            ds_val = max(0.0, min(1.0, float(api_dense_map[top_idx])))
            confidence = 0.65 * confidence + 0.35 * ds_val
            basis = f"{basis};dense_sim={ds_val:.3f}"

        oos_reason = check_out_of_scope_intent(q)
        if oos_reason is not None:
            should_refuse = True
            refuse_reason = oos_reason
            confidence = min(confidence, max(0.0, th - 0.15))
            basis = f"{basis};intent_gate={oos_reason}"
        elif top_idx is None:
            should_refuse, refuse_reason = True, "empty"
        elif confidence < th:
            should_refuse = True
            refuse_reason = "low_score" if zero_signal else "low_confidence"
        else:
            should_refuse, refuse_reason = False, None

        chunks: list[dict[str, Any]] = []
        for rank, (idx, score) in enumerate(hits[:top_k], start=1):
            ch = self.chunks[idx]
            chunks.append(
                {
                    "rank": rank,
                    "chunkId": ch.chunk_id,
                    "source": ch.source,
                    "title": ch.title,
                    "heading": ch.heading,
                    "citation": ch.citation,
                    "content": ch.content[:1200],
                    "score": round(float(score), 4),
                    "kwScore": round(float(raw_bm25.get(idx, 0.0)), 4)
                    if raw_bm25
                    else None,
                    "vecSim": round(float(raw_vec[idx]), 4) if idx in raw_vec else None,
                    "rerankScore": round(float(raw_rerank[idx]), 4)
                    if idx in raw_rerank
                    else None,
                }
            )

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

    def search(
        self,
        query: str,
        *,
        limit: int = 3,
        mode: str = "hybrid_rerank",
        threshold: float | None = None,
    ) -> dict[str, Any]:
        """按指定策略检索知识切片，返回带引用来源、绝对置信度与拒答判定的结构化结果。"""
        q = (query or "").strip()
        top_k = max(1, min(int(limit or 3), 8))
        if not q or not self.chunks:
            return {
                "mode": mode,
                "backend": "none",
                "indexVersion": INDEX_VERSION,
                "degradedMode": None,
                "rerankReason": None,
                "backendError": None,
                "shouldRefuse": True,
                "confidence": 0.0,
                "confidenceBasis": "coverage=0.000;bm25_raw=0.000",
                "refuseReason": "empty",
                "threshold": round(
                    float(
                        threshold
                        if threshold is not None
                        else REFUSE_THRESHOLDS.get(mode, REFUSE_THRESHOLDS["default"])
                    ),
                    4,
                ),
                "thresholdMode": "absolute",
                "hits": [],
                "chunks": [],
            }

        hits, raw_bm25, raw_vec, raw_rerank, meta = self._hits_for_mode(q, mode)
        return self._build_result(
            q, mode, hits, raw_bm25, raw_vec, raw_rerank, top_k, threshold, meta
        )

    def debug_search(
        self,
        query: str,
        *,
        mode: str = "hybrid_rerank",
        limit: int = 3,
        threshold: float | None = None,
        stage_size: int = 8,
    ) -> dict[str, Any]:
        """返回各阶段分数（bm25 / vector / rrf / rerank）与置信度构成，供 rag_debug 复现。"""
        result = self.search(query, limit=limit, mode=mode, threshold=threshold)
        q = (query or "").strip()
        if not q or not self.chunks:
            result["stages"] = {"bm25": [], "vector": [], "rrf": [], "rerank": []}
            return result

        bm25_hits = self._score_bm25(q)
        if mode == "hybrid_api_rerank":
            vec_hits = self._score_api_dense(q)
            if not vec_hits:
                vec_hits = self._score_vector(q)
            rrf_hits = self._fuse_rrf(bm25_hits, vec_hits) if vec_hits else []
            rerank_hits = (
                self._rerank(
                    q, rrf_hits, bm25_scores=dict(bm25_hits), vec_scores=dict(vec_hits)
                )
                if rrf_hits
                else []
            )
        elif mode == "hybrid_bge_rerank":
            vec_hits = self._score_dense(q)
            rrf_hits = self._fuse_rrf(bm25_hits, vec_hits) if vec_hits else []
            rerank_hits = (
                self._rerank(
                    q, rrf_hits, bm25_scores=dict(bm25_hits), vec_scores=dict(vec_hits)
                )
                if rrf_hits
                else []
            )
        else:
            vec_hits = (
                self._score_vector(q)
                if mode in ("vector", "hybrid_rrf", "hybrid_rerank")
                else []
            )
            rrf_hits = self._fuse_rrf(bm25_hits, vec_hits) if vec_hits else []
            rerank_hits = (
                self._rerank(
                    q,
                    rrf_hits,
                    bm25_scores=dict(bm25_hits),
                    vec_scores=dict(vec_hits),
                )
                if mode == "hybrid_rerank"
                else []
            )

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
            "bm25": _stage(bm25_hits),
            "vector": _stage(vec_hits),
            "rrf": _stage(rrf_hits),
            "rerank": _stage(rerank_hits),
        }
        return result


_RETRIEVER_CACHE: dict[tuple[str, str, bool], KnowledgeRetriever] = {}


def _dir_fingerprint(knowledge_dir: Path) -> str:
    if not knowledge_dir.exists():
        return "missing"
    h = hashlib.md5()
    for p in sorted(knowledge_dir.glob("*.md")):
        st = p.stat()
        h.update(f"{p.name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
    return h.hexdigest()


def get_retriever(knowledge_dir: Path, *, use_concepts: bool = True) -> KnowledgeRetriever:
    """按目录内容指纹 + 概念词典开关缓存检索索引，知识文件变更时自动重建。"""
    key = (str(knowledge_dir.resolve()), _dir_fingerprint(knowledge_dir), bool(use_concepts))
    cached = _RETRIEVER_CACHE.get(key)
    if cached is not None:
        return cached
    # 仅保留该目录最新快照
    resolved = key[0]
    for old_key in [k for k in _RETRIEVER_CACHE if k[0] == resolved]:
        _RETRIEVER_CACHE.pop(old_key, None)
    retriever = KnowledgeRetriever(knowledge_dir, use_concepts=bool(use_concepts))
    _RETRIEVER_CACHE[key] = retriever
    return retriever


def search_knowledge_chunks(
    knowledge_dir: Path,
    query: str,
    *,
    limit: int = 3,
    mode: str = "hybrid_rerank",
    threshold: float | None = None,
    use_concepts: bool = True,
) -> dict[str, Any]:
    return get_retriever(knowledge_dir, use_concepts=use_concepts).search(
        query, limit=limit, mode=mode, threshold=threshold
    )
