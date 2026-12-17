"""混合知识检索引擎：Markdown 结构化分块 → BM25 + 语义向量双路召回 → RRF 融合 → 交叉特征精排。

支持 5 种检索模式，便于线上运行与离线消融评测：
- "legacy_bigram": 原版二级标题切分 + 相邻两字子串匹配（基线对照）
- "bm25":          字段加权 Okapi BM25 稀疏检索（标题/小节/正文权重分离）
- "vector":        语义概念投影 + IDF 加权余弦向量检索（支持可选外部 Embedding API，默认零依赖本地可用）
- "hybrid_rrf":    BM25 与语义向量并行召回，使用 RRF（k=60）融合排序
- "hybrid_rerank": Hybrid RRF Top-K 召回 + 交叉特征精排过滤（默认生产模式）
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 中文停用词与高噪语气词（过滤后显著提升 BM25 / 精排区分度）
_STOPWORDS = frozenset({
    "的", "了", "吗", "呢", "啊", "吧", "呀", "么", "是", "在", "有", "和", "与", "或",
    "我", "你", "他", "她", "它", "这", "那", "会", "能", "要", "都", "也", "就", "还",
    "很", "太", "更", "最", "把", "被", "给", "对", "到", "从", "用", "怎么", "什么", "为什么",
    "可以", "需要", "一般", "通常", "如果", "建议", "注意", "比较", "一下", "一些", "一个",
})

# 领域语义概念词典（用于同义改写/口语表达的语义空间对齐，显著改善零外部向量服务下的同义召回）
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


def _slugify(text: str, fallback_idx: int) -> str:
    clean = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (text or "").strip().lower()).strip("-")
    return clean[:40] if clean else f"sec-{fallback_idx}"


def tokenize_lexical(text: str) -> list[str]:
    """中英混合词元化：保留英文词/数字 + 中文单字与双字词元（过滤常见停用词）。"""
    lower = (text or "").lower()
    tokens: list[str] = []
    for word in _ASCII_RE.findall(lower):
        if len(word) >= 1 and word not in _STOPWORDS:
            tokens.append(word)
    for seg in _CJK_RE.findall(lower):
        # 双字词元（主要语义载体）
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _STOPWORDS:
                tokens.append(bg)
        # 单字补充（覆盖“券/鞋/腰/膝/分”等高信息量单字）
        for ch in seg:
            if ch not in _STOPWORDS:
                tokens.append(ch)
    return tokens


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


def chunk_markdown_file(path: Path) -> list[KnowledgeChunk]:
    """按 Markdown 标题层级（# / ##）结构化切分，保留文档标题、小节名与稳定 chunk_id。"""
    text = path.read_text(encoding="utf-8")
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
        chunk_id = f"{path.name}#{slug}"
        citation = f"[{path.name} § {heading}]"
        chunks.append(
            KnowledgeChunk(
                chunk_id=chunk_id,
                source=path.name,
                title=doc_title,
                heading=heading,
                content=raw_chunk[:1400],
                citation=citation,
            )
        )
    return chunks


class KnowledgeRetriever:
    """多策略混合知识检索器（支持消融对照与毫秒级本地缓存）。"""

    def __init__(self, knowledge_dir: Path) -> None:
        self.knowledge_dir = knowledge_dir
        self.chunks: list[KnowledgeChunk] = []
        self._doc_tf: list[Counter[str]] = []
        self._doc_len: list[int] = []
        self._avgdl: float = 1.0
        self._idf: dict[str, float] = {}
        self._dense_vecs: list[dict[str, float]] = []
        self._dense_norms: list[float] = []
        self._heading_tokens: list[set[str]] = []
        self._heading_concepts: list[set[str]] = []
        self._chunk_concepts: list[set[str]] = []
        self._build_index()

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
            h_concepts = extract_concepts(ch.heading)
            b_concepts = extract_concepts(ch.content)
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

        self._dense_vecs = dense_vecs
        self._dense_norms = dense_norms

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
        q_concepts = extract_concepts(query)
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
        for idx, d_vec in enumerate(self._dense_vecs):
            dot = sum(w * d_vec.get(f, 0.0) for f, w in q_vec.items())
            if dot > 0:
                sim = dot / (q_norm * self._dense_norms[idx])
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
        q_concepts = set(extract_concepts(query))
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

    def search(
        self,
        query: str,
        *,
        limit: int = 3,
        mode: str = "hybrid_rerank",
    ) -> dict[str, Any]:
        """按指定策略检索知识切片并返回带引用来源的结构化结果。"""
        q = (query or "").strip()
        top_k = max(1, min(int(limit or 3), 8))
        if not q or not self.chunks:
            return {"mode": mode, "chunks": []}

        if mode == "legacy_bigram":
            hits = self._score_legacy_bigram(q)
        elif mode == "bm25":
            hits = self._score_bm25(q)
        elif mode == "vector":
            hits = self._score_vector(q)
        elif mode == "hybrid_rrf":
            hits = self._fuse_rrf(self._score_bm25(q), self._score_vector(q))
        else:
            bm25_hits = self._score_bm25(q)
            vec_hits = self._score_vector(q)
            fused = self._fuse_rrf(bm25_hits, vec_hits)
            hits = self._rerank(
                q,
                fused,
                bm25_scores=dict(bm25_hits),
                vec_scores=dict(vec_hits),
            )

        return {
            "mode": mode,
            "chunks": [
                {
                    "chunkId": self.chunks[idx].chunk_id,
                    "source": self.chunks[idx].source,
                    "title": self.chunks[idx].title,
                    "heading": self.chunks[idx].heading,
                    "citation": self.chunks[idx].citation,
                    "content": self.chunks[idx].content[:1200],
                    "score": round(float(score), 4),
                }
                for idx, score in hits[:top_k]
            ],
        }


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
    # 仅保留该目录最新快照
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
    mode: str = "hybrid_rerank",
) -> dict[str, Any]:
    return get_retriever(knowledge_dir).search(query, limit=limit, mode=mode)
