"""pgvector 冒烟测试：验证记忆写入/检索链路，并确认查询确实走了 HNSW 索引。

用途：本地或 CI 上快速确认数据库扩展、索引参数和 SQLAlchemy 向量绑定是否正常；
测试数据全部挂在 TEST_USER_ID 下，结束后清理，不影响真实用户。
依赖：app.db、app.embeddings、app.memory.memory_repository / models。
"""

import asyncio
import sys
from pathlib import Path

from sqlalchemy import delete, text

# 允许以脚本方式直接运行
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal
from app.embeddings import FastEmbedEmbeddingFunction
from app.memory.memory_repository import MemoryRepository
from app.memory.models import Memory, MemoryHistory

# 专用测试用户，避免污染真实数据；运行前后都会清理
TEST_USER_ID = 999999


async def main() -> None:
    """写入三条样例记忆、检索并检查执行计划，失败时以非零码退出。"""
    embedder = FastEmbedEmbeddingFunction()
    facts = [
        ("knee_injury", "constraint", "用户膝盖不适，避免高冲击和深蹲类训练。"),
        ("run_time", "preference", "用户偏好早上跑步，每周最多训练四次。"),
        ("goal", "goal", "用户目标是在三个月内完成 10 公里。"),
    ]
    vectors = embedder([fact[2] for fact in facts])

    async with SessionLocal() as session:
        await session.execute(delete(MemoryHistory).where(MemoryHistory.user_id == TEST_USER_ID))
        await session.execute(delete(Memory).where(Memory.user_id == TEST_USER_ID))
        for (key, memory_type, value), vector in zip(facts, vectors):
            await MemoryRepository.upsert(
                session,
                user_id=TEST_USER_ID,
                memory_key=key,
                memory_type=memory_type,
                value=value,
                embedding=vector,
                confidence=0.9,
            )
        await session.commit()

        query = "我膝盖不舒服，训练要注意什么？"
        query_vector = embedder.embed_query([query])[0]
        results = await MemoryRepository.search(
            session,
            TEST_USER_ID,
            query_vector,
            top_k=3,
            ef_search=40,
        )
        print("query:", query)
        for item in results:
            print(f"  distance={item['distance']:.4f}  {item['memory_key']}: {item['value']}")

        # 关掉顺序扫描和显式排序，强制走 HNSW，从执行计划里确认索引被使用
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        await session.execute(text("SET LOCAL enable_sort = off"))
        await session.execute(text("SET LOCAL hnsw.ef_search = 40"))
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        vector_literal = "[" + ",".join(str(float(x)) for x in query_vector) + "]"
        plan = await session.execute(
            text(
                "EXPLAIN (ANALYZE, BUFFERS) "
                "SELECT id FROM agent_memory "
                "WHERE user_id = :uid AND status = 'active' AND embedding IS NOT NULL "
                "ORDER BY embedding <=> CAST(:q AS vector) LIMIT 3"
            ),
            {"uid": TEST_USER_ID, "q": vector_literal},
        )
        lines = [row[0] for row in plan]
        print("\nEXPLAIN:")
        print("\n".join(lines))
        used_hnsw = any("idx_memory_embedding_hnsw" in line for line in lines)
        print("\nHNSW index used:", used_hnsw)

        await session.execute(delete(MemoryHistory).where(MemoryHistory.user_id == TEST_USER_ID))
        await session.execute(delete(Memory).where(Memory.user_id == TEST_USER_ID))
        await session.commit()

        if not results or not used_hnsw:
            raise SystemExit("pgvector smoke test failed")


if __name__ == "__main__":
    asyncio.run(main())
