"""长期记忆 30 条评测：canonical 10 + 召回 10 + forget 10。

不调用 LLM；使用真实 PostgreSQL + pgvector + 本地 embedding。
测试用户 999998，结束后清理。
"""

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal
from app.embeddings import FastEmbedEmbeddingFunction
from app.memory.canonical import resolve_canonical_key
from app.memory.forget import resolve_forget_candidates
from app.memory.memory_repository import MemoryRepository
from app.memory.models import Memory, MemoryDecision, MemoryHistory

UID = 999998
RESULTS: list[dict] = []

SEEDS = [
    ("constraint.knee_injury", "constraint", "膝盖有伤，避免跑步和深蹲"),
    ("preference.training_time", "preference", "习惯早上六点跑步"),
    ("goal.10k", "goal", "今年完成10公里跑进60分钟"),
    ("constraint.max_weekly_training_sessions", "constraint", "每周最多训练三次"),
    ("profile.occupation", "profile", "软件工程师"),
    ("profile.name", "profile", "张三丰"),
    ("profile.running_experience", "profile", "跑步两年，每周三次"),
    ("goal.marathon_sub3", "goal", "想跑马拉松，目标三小时以内"),
    ("preference.training_intensity", "preference", "偏好低强度有氧训练"),
    ("preference.sport", "preference", "喜欢游泳和骑行"),
]


def _case(category: str, case_id: str, passed: bool, detail: str, **extra) -> None:
    RESULTS.append({
        "category": category,
        "id": case_id,
        "passed": bool(passed),
        "detail": detail,
        **extra,
    })


async def cleanup() -> None:
    async with SessionLocal() as session:
        await session.execute(delete(MemoryHistory).where(MemoryHistory.user_id == UID))
        await session.execute(delete(MemoryDecision).where(MemoryDecision.user_id == UID))
        await session.execute(delete(Memory).where(Memory.user_id == UID))
        await session.commit()


async def seed(embedder) -> dict[str, int]:
    values = [value for _, _, value in SEEDS]
    vectors = await asyncio.to_thread(embedder, values)
    ids: dict[str, int] = {}
    async with SessionLocal() as session:
        for (canonical, mtype, value), vector in zip(SEEDS, vectors):
            key = canonical.split(".", 1)[1]
            memory = await MemoryRepository.upsert(
                session,
                UID,
                key,
                mtype,
                value,
                embedding=vector,
                confidence=0.9,
                canonical_key=canonical,
                canonical_source="fallback",
            )
            ids[canonical] = memory.id
        # 两条同 value，用于歧义 forget
        for index in (1, 2):
            value = "相同测试值"
            vector = (await asyncio.to_thread(embedder, [value]))[0]
            memory = await MemoryRepository.upsert(
                session,
                UID,
                f"same_value_{index}",
                "preference",
                value,
                embedding=vector,
                confidence=0.8,
                canonical_key=f"preference.same_value_{index}",
                canonical_source="fallback",
            )
            ids[f"preference.same_value_{index}"] = memory.id
        await session.commit()
    return ids


async def main() -> None:
    await cleanup()
    embedder = FastEmbedEmbeddingFunction()
    try:
        async with SessionLocal() as session:
            canonical_cases = [
                ("user_name", "profile", "profile.name", "alias"),
                ("nickname", "profile", "profile.name", "alias"),
                ("name", "profile", "profile.name", "alias"),
                ("knee_pain", "constraint", "constraint.knee_injury", "alias"),
                ("max_training_sessions_per_week", "constraint",
                 "constraint.max_weekly_training_sessions", "alias"),
                ("10k_goal", "goal", "goal.10k", "alias"),
                ("morning_running_preference", "preference",
                 "preference.training_time", "alias"),
                ("occupation", "profile", "profile.occupation", "alias"),
                ("marathon_sub3", "goal", "goal.marathon_sub3", "fallback"),
                ("goal.10k", "goal", "goal.10k", "canonical"),
            ]
            for index, (raw, mtype, expected, expected_source) in enumerate(canonical_cases, 1):
                actual, source = await resolve_canonical_key(session, mtype, raw)
                _case(
                    "canonical", f"c{index}",
                    actual == expected and source == expected_source,
                    f"{raw} -> {actual} ({source}), expected {expected} ({expected_source})",
                )

        ids = await seed(embedder)

        recall_cases = [
            ("膝盖疼怎么训练", "constraint.knee_injury"),
            ("我一般什么时候跑步", "preference.training_time"),
            ("我的10公里目标", "goal.10k"),
            ("每周最多练几次", "constraint.max_weekly_training_sessions"),
            ("我做什么工作", "profile.occupation"),
            ("我叫张三丰", "profile.name"),
            ("我的跑步经验", "profile.running_experience"),
            ("想跑马拉松", "goal.marathon_sub3"),
            ("训练强度偏好", "preference.training_intensity"),
            ("我喜欢什么运动", "preference.sport"),
        ]
        async with SessionLocal() as session:
            for index, (query, expected_key) in enumerate(recall_cases, 1):
                vector = (await asyncio.to_thread(embedder.embed_query, [query]))[0]
                rows = await MemoryRepository.search(session, UID, vector, top_k=5)
                keys = [row["memory_key"] for row in rows]
                actual = expected_key.split(".", 1)[1]
                _case(
                    "recall", f"r{index}", actual in keys,
                    f"{query} -> {keys}, expected {actual}",
                )

        forget_cases = [
            ("f1", "忘掉膝盖受伤", "knee_pain", "constraint.knee_injury", True),
            ("f2", "忘掉膝盖受伤", "occupation", None, False),
            ("f3", "忘掉张三丰", None, "profile.name", True),
            ("f4", "忘掉每周最多训练三次", None,
             "constraint.max_weekly_training_sessions", True),
            ("f5", "忘记我的工作", None, "profile.occupation", False),
            ("f6", "删除10公里目标", None, "goal.10k", False),
            ("f7", "忘掉我的名字", "user_name", "profile.name", False),
            ("f8", "忘掉膝盖伤", "constraint.knee_injury", "constraint.knee_injury", True),
            ("f9", "忘掉香蕉", None, None, False),
            ("f10", "忘掉相同测试值", None, "preference.same_value_1", False),
        ]
        async with SessionLocal() as session:
            for case_id, text, model_key, expected_top, expect_auto in forget_cases:
                resolution = await resolve_forget_candidates(
                    session, UID, text, model_key=model_key,
                )
                top = resolution.candidates[0].canonical_key if resolution.candidates else None
                auto = resolution.auto_delete_memory_id is not None
                if expected_top is None:
                    passed = not auto
                    detail = f"auto={auto}, candidates={len(resolution.candidates)}"
                else:
                    passed = top == expected_top and auto == expect_auto
                    detail = f"top={top}, auto={auto}, expected={expected_top}/{expect_auto}"
                _case("forget", f"{case_id}", passed, detail)

    finally:
        await cleanup()
        path = Path(__file__).with_name("memory_result.json")
        path.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")

    total = len(RESULTS)
    passed = sum(item["passed"] for item in RESULTS)
    print(f"SUMMARY {passed}/{total} = {passed / total:.1%}")
    for category in ("canonical", "recall", "forget"):
        subset = [item for item in RESULTS if item["category"] == category]
        print(f"{category}: {sum(item['passed'] for item in subset)}/{len(subset)}")
    for item in RESULTS:
        if not item["passed"]:
            print("FAIL", item["category"], item["id"], item["detail"])
    print("detail:", Path(__file__).with_name("memory_result.json"))


if __name__ == "__main__":
    asyncio.run(main())
