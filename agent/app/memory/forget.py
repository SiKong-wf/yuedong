"""长期记忆 forget 候选召回。

自然语言“忘掉 X”不能只靠模型输出 key 精确删除。本模块按确定性优先级找候选：
1. 模型 key / canonical key 精确匹配
2. 别名表映射后精确匹配
3. value 精确匹配
4. pg_trgm 对 memory_key/value 做模糊匹配
5. 向量对 value 做语义召回

0 条 -> not found；1 条高置信精确命中 -> 允许自动软删除；
多条或模糊命中 -> 返回候选，让用户确认，绝不静默删多条。
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..embeddings import FastEmbedEmbeddingFunction
from .canonical import find_alias_canonical
from .models import Memory

logger = logging.getLogger(__name__)

_embedder = FastEmbedEmbeddingFunction()

# “忘掉张三”这类说法先剥掉常见动词，便于和短 value 精确匹配
_FORGET_PREFIX = re.compile(
    r"^(请|帮我|麻烦)?\s*(忘掉|忘记|别记|不要记|删除|删掉)\s*",
)


def _text_variants(text: str) -> set[str]:
    value = (text or "").strip()
    variants = {value} if value else set()
    stripped = _FORGET_PREFIX.sub("", value).strip()
    if stripped:
        variants.add(stripped)
    return variants


@dataclass
class ForgetCandidate:
    id: int
    memory_key: str
    canonical_key: str
    memory_type: str
    value: str
    confidence: float
    score: float
    strategy: str


def _candidate_matches_text(candidate: ForgetCandidate, text: str) -> bool:
    """防止模型猜到一个“存在但无关”的 key：自动删前要求文本有证据重叠。"""
    query = (text or "").lower()
    if not query:
        return False
    for value in (candidate.value or "", candidate.memory_key or "", candidate.canonical_key or ""):
        value = value.lower()
        if not value:
            continue
        if value in query or query in value:
            return True
        # 中文短文本没有空格，用 2-gram 粗略判断“膝盖”“训练”等重叠
        for index in range(max(0, len(value) - 1)):
            if value[index:index + 2] in query:
                return True
    return False


@dataclass
class ForgetResolution:
    candidates: list[ForgetCandidate] = field(default_factory=list)
    auto_delete_memory_id: int | None = None
    strategy: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [candidate.__dict__ for candidate in self.candidates],
            "autoDeleteMemoryId": self.auto_delete_memory_id,
            "strategy": self.strategy,
        }


def _candidate(memory: Memory, score: float, strategy: str) -> ForgetCandidate:
    return ForgetCandidate(
        id=memory.id,
        memory_key=memory.memory_key,
        canonical_key=memory.canonical_key or memory.memory_key,
        memory_type=memory.memory_type,
        value=memory.value,
        confidence=float(memory.confidence),
        score=round(float(score), 4),
        strategy=strategy,
    )


async def resolve_forget_candidates(
        session: AsyncSession,
        user_id: int,
        user_text: str,
        model_key: str | None = None,
        model_value: str | None = None,
) -> ForgetResolution:
    """按精确到模糊的顺序召回 forget 候选。"""
    best: dict[int, ForgetCandidate] = {}
    text = (user_text or "").strip()
    limit = max(1, min(settings.forget_candidate_limit, 20))

    def add(memory: Memory, score: float, strategy: str) -> None:
        current = best.get(memory.id)
        if current is None or score > current.score:
            best[memory.id] = _candidate(memory, score, strategy)

    # 1. 模型 key / canonical key 精确匹配
    if model_key:
        raw_key = model_key.strip().lower()
        memory = await session.scalar(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.status == "active",
                Memory.memory_key == raw_key,
            )
        )
        if memory is not None:
            add(memory, 1.0, "key")

        if "." in raw_key:
            memories = list(await session.scalars(
                select(Memory).where(
                    Memory.user_id == user_id,
                    Memory.status == "active",
                    Memory.canonical_key == raw_key,
                )
            ))
            for item in memories:
                add(item, 0.98, "key")

        canonical = await find_alias_canonical(session, model_key)
        if canonical:
            memories = list(await session.scalars(
                select(Memory).where(
                    Memory.user_id == user_id,
                    Memory.status == "active",
                    Memory.canonical_key == canonical,
                )
            ))
            for item in memories:
                add(item, 0.95, "alias")

    # 2. value 精确匹配（模型给的 value / 用户原话）
    exact_values = {
        value.strip().lower()
        for value in (model_value, *_text_variants(text))
        if value and value.strip()
    }
    for value in exact_values:
        memories = list(await session.scalars(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.status == "active",
                func.lower(Memory.value) == value,
            )
        ))
        for item in memories:
            add(item, 0.90, "value")

    # 3. pg_trgm 模糊匹配 key / value
    if text:
        try:
            for column in (Memory.memory_key, Memory.value):
                similarity = func.similarity(column, text).label("similarity")
                rows = await session.execute(
                    select(Memory, similarity)
                    .where(
                        Memory.user_id == user_id,
                        Memory.status == "active",
                        similarity >= settings.forget_trgm_threshold,
                    )
                    .order_by(desc(similarity))
                    .limit(limit)
                )
                for memory, value in rows:
                    score = min(0.85, 0.5 + 0.4 * float(value))
                    add(memory, score, "trgm")
        except Exception:
            logger.exception("forget trigram 召回失败 user=%s", user_id)

    # 4. 向量语义召回
    if text:
        try:
            query_vector = (await asyncio.to_thread(
                _embedder.embed_query, [text[:1000]],
            ))[0]
            distance = Memory.embedding.cosine_distance(query_vector).label("distance")
            rows = await session.execute(
                select(Memory, distance)
                .where(
                    Memory.user_id == user_id,
                    Memory.status == "active",
                    Memory.embedding.is_not(None),
                )
                .order_by(distance)
                .limit(limit)
            )
            for memory, value in rows:
                score = max(0.0, 1.0 - float(value)) * 0.7
                if score >= 0.2:
                    add(memory, score, "vector")
        except Exception:
            logger.exception("forget 向量召回失败 user=%s", user_id)

    candidates = sorted(best.values(), key=lambda item: item.score, reverse=True)[:limit]
    # 精确命中（key/alias/value）优先；只要恰好一条精确命中，就可以自动删，
    # 不被同批的 trgm/vector 模糊候选干扰。
    exact = [
        item for item in candidates
        if item.strategy in {"key", "alias", "value"}
        and item.score >= settings.forget_auto_delete_score
    ]
    # 模型可能猜到一个存在但无关的 key；精确命中也要有文本证据才自动删，
    # 否则只返回候选让用户确认。
    safe_exact = [
        item for item in exact
        if item.strategy == "value" or _candidate_matches_text(item, text)
    ]
    auto_id = None
    strategy = None
    if len(exact) == 1 and len(safe_exact) == 1:
        auto_id = exact[0].id
        strategy = exact[0].strategy
    return ForgetResolution(
        candidates=candidates,
        auto_delete_memory_id=auto_id,
        strategy=strategy,
    )
