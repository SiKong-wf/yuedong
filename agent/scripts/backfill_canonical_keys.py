"""回填 agent_memory.canonical_key。

用法：
    python scripts/backfill_canonical_keys.py --dry-run
    python scripts/backfill_canonical_keys.py --apply

规则：
- 已有 canonical_key 的保留
- 模型 key 已带 type. 前缀的视为 canonical
- 命中别名表 -> alias
- 未命中 -> <type>.<normalized_key>，标记 fallback

冲突处理：
同一 (user_id, canonical_key) 有多条 active 时，按 confidence、updated_at、id
选 winner；loser 写 agent_memory_history 并标记 superseded，然后写入同一个
canonical_key（部分唯一索引只约束 active，因此不冲突）。
"""

import argparse
import asyncio
import sys
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal
from app.memory.canonical import (
    fallback_canonical_key,
    normalize_alias,
)
from app.memory.models import Memory, MemoryHistory, MemoryKeyAlias, utcnow


def resolve_with_map(
        memory: Memory,
        aliases: dict[str, str],
        refresh_aliases: bool = False,
) -> tuple[str, str]:
    source = memory.canonical_source or ""
    # manual/canonical 是人工或模型明确指定的身份，永远保留
    if memory.canonical_key and source in {"manual", "canonical"}:
        return memory.canonical_key, source
    # 默认模式只补空/fallback；refresh 模式允许已标记 alias 的行重新解析
    if memory.canonical_key and source != "fallback" and not refresh_aliases:
        return memory.canonical_key, source

    raw = (memory.memory_key or "").strip()
    prefix = f"{(memory.memory_type or '').strip().lower()}."
    if raw.lower().startswith(prefix):
        return raw.lower(), "canonical"
    alias = aliases.get(normalize_alias(raw))
    if alias:
        return alias, "alias"
    # 没有别名时保留已有身份，避免无意义改写
    if memory.canonical_key:
        return memory.canonical_key, source or "fallback"
    return fallback_canonical_key(memory.memory_type, raw), "fallback"


async def main(apply: bool, refresh_aliases: bool = False) -> None:
    async with SessionLocal() as session:
        alias_rows = list(await session.scalars(
            select(MemoryKeyAlias).where(MemoryKeyAlias.status == "active")
        ))
        aliases = {row.alias: row.canonical_key for row in alias_rows}

        memories = list(await session.scalars(
            select(Memory).order_by(Memory.user_id, Memory.id)
        ))
        groups: dict[tuple[int, str], list[Memory]] = defaultdict(list)
        resolved: list[tuple[Memory, str, str]] = []
        for memory in memories:
            canonical_key, source = resolve_with_map(memory, aliases, refresh_aliases)
            resolved.append((memory, canonical_key, source))
            groups[(memory.user_id, canonical_key)].append(memory)

        print(f"memories={len(memories)} groups={len(groups)} aliases={len(aliases)}")
        changed = 0
        conflicts = 0
        for memory, canonical_key, source in resolved:
            if memory.canonical_key != canonical_key or memory.canonical_source != source:
                changed += 1
                print(
                    f"  [{source}] user={memory.user_id} key={memory.memory_key} "
                    f"-> {canonical_key}"
                )

        now = utcnow()
        for (user_id, canonical_key), items in groups.items():
            active = [item for item in items if item.status == "active"]
            if len(active) > 1:
                conflicts += 1
                active.sort(
                    key=lambda item: (
                        float(item.confidence),
                        item.updated_at,
                        item.id,
                    ),
                    reverse=True,
                )
                winner = active[0]
                losers = active[1:]
                print(
                    f"  conflict user={user_id} canonical={canonical_key} "
                    f"winner={winner.id} losers={[item.id for item in losers]}"
                )
                # 先标记非 active，避免部分唯一索引在写 canonical 时冲突
                for loser in losers:
                    exists = await session.scalar(
                        select(MemoryHistory.id).where(
                            MemoryHistory.memory_id == loser.id,
                            MemoryHistory.version == loser.version,
                        ).limit(1)
                    )
                    if not exists:
                        session.add(MemoryHistory(
                            memory_id=loser.id,
                            user_id=loser.user_id,
                            version=loser.version,
                            value=loser.value,
                            confidence=loser.confidence,
                            source_conversation_id=loser.source_conversation_id,
                            source_message_id=loser.source_message_id,
                            created_at=now,
                        ))
                    loser.status = "superseded"
                    loser.version += 1
                    loser.updated_at = now
                await session.flush()
                for loser in losers:
                    loser.canonical_key = canonical_key
                    loser.canonical_source = "fallback"
                await session.flush()

            for item, key, source in resolved:
                if item.user_id != user_id:
                    continue
                if key != canonical_key:
                    continue
                item.canonical_key = canonical_key
                item.canonical_source = source

        if apply:
            await session.commit()
            print(f"APPLIED changed={changed} conflicts={conflicts}")
        else:
            await session.rollback()
            print(f"DRY-RUN changed={changed} conflicts={conflicts} (rolled back)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真正写入数据库")
    parser.add_argument("--dry-run", action="store_true", help="只输出报告")
    parser.add_argument(
        "--refresh-aliases",
        action="store_true",
        help="重新解析已标记 alias/fallback 的行（别名表变更后使用）",
    )
    args = parser.parse_args()
    asyncio.run(main(
        apply=args.apply and not args.dry_run,
        refresh_aliases=args.refresh_aliases,
    ))
