"""无状态并发压测脚本（真实 MySQL 8 + Redis 7/8，Mock LLM）。

验证场景：
1. 30 并发用户流式对话（验证短事务连接池无泄漏、p95 耗时健康、全员成功落库）；
2. 同会话 10 并发连点（验证 Redis gen:{uid}:{cid} 仅 1 个成功、其余被 ConversationBusyError 拦截）；
3. 双并发 Worker 同时巡检同一批脏用户（验证 Redis worker:lock:{uid} 防重入、无死锁、无重复提取）。

用法：
    python scripts/bench_stateless_concurrency.py
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import time
from datetime import timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from sqlalchemy import text, update

from app.auth import UserIdentity
from app.config import settings
from app.db.engine import checked_out_connections, close_db, init_db, session_scope
from app.db.models import CoachConversation
from app.db.redis_client import close_redis, get_redis, init_redis
from app.engine.orchestrator import run_coach_chat
from app.workspace.conv_store import create_conversation, list_messages
from app.workspace.lifecycle import mark_user_dirty, run_lifecycle_pass
from app.workspace.sandbox import ConversationBusyError, utcnow


def _mock_stream(text_reply: str = "压测回复：建议今晚慢跑 30 分钟并注意热身。"):
    async def _gen():
        for i in range(0, len(text_reply), 6):
            await asyncio.sleep(0.005)
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=text_reply[i : i + 6], tool_calls=None))],
                usage=None,
            )
        yield SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30, total_tokens=150),
        )

    return _gen()


class MockStreamingLLM:
    class _Completions:
        async def create(self, **kwargs):
            return _mock_stream()

    chat = SimpleNamespace(completions=_Completions())


async def run_benchmark() -> dict:
    # 默认压测独立测试库与 DB 15，绝不污染正式 yuedong_coach
    settings.coach_mysql_database = os.getenv("COACH_BENCH_MYSQL_DATABASE", "yuedong_coach_test")
    settings.redis_key_prefix = "yuedong:coach:bench"
    settings.trace_sink = "stdout"
    settings.trace_enabled = False
    if os.getenv("COACH_BENCH_REDIS_URL"):
        settings.coach_redis_url = os.getenv("COACH_BENCH_REDIS_URL", "")
    elif os.getenv("COACH_TEST_REDIS_URL"):
        settings.coach_redis_url = os.getenv("COACH_TEST_REDIS_URL", "")

    await init_db()
    redis_ok = await init_redis()
    if not redis_ok:
        raise RuntimeError("Redis 不可达，无法运行真实 MySQL + Redis 并发压测")

    # 清空压测库表与 Redis 前缀
    async with session_scope() as session:
        for tbl in (
            "coach_message_extra",
            "coach_message",
            "coach_conversation",
            "coach_stage1_pending",
            "coach_stage1_failed",
            "coach_rejected_note",
            "coach_user_meta",
            "coach_note",
            "coach_plan",
            "coach_health_proposal",
            "coach_health",
            "coach_action_ticket",
        ):
            await session.execute(text(f"TRUNCATE TABLE `{tbl}`"))
    r = get_redis()
    keys = [k async for k in r.scan_iter(match=f"{settings.redis_key_prefix}:*", count=200)]
    if keys:
        await r.delete(*keys)

    llm = MockStreamingLLM()
    user_count = 30
    latencies_ms: list[float] = []
    peak_checked_out = 0

    async def _one_user(uid: int) -> str:
        nonlocal peak_checked_out
        ident = UserIdentity(user_id=uid, token=f"tok-{uid}", username=f"u{uid}", role="USER")
        t0 = time.perf_counter()
        res1 = await run_coach_chat(ident, f"用户{uid}今天想夜跑30分钟", llm_client=llm)
        peak_checked_out = max(peak_checked_out, checked_out_connections())
        await run_coach_chat(ident, "周末也想练游泳", conversation_id=res1["conversation_id"], llm_client=llm)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        return str(res1["conversation_id"])

    t_start = time.perf_counter()
    conv_ids = await asyncio.gather(*(_one_user(1000 + i) for i in range(user_count)))
    wall_chat_ms = round((time.perf_counter() - t_start) * 1000.0, 1)

    # 场景 2：同会话 10 并发连点，仅 1 个应成功，其余 9 个被 Redis gen 锁拦截
    hot_uid = 2000
    hot_ident = UserIdentity(user_id=hot_uid, token="tok-hot", username="hot", role="USER")
    hot_conv = await create_conversation(hot_uid, title="防连点压测")

    async def _burst_click(i: int) -> str:
        try:
            await run_coach_chat(hot_ident, f"连点{i}", conversation_id=hot_conv["id"], llm_client=llm)
            return "ok"
        except ConversationBusyError:
            return "busy"

    burst_results = await asyncio.gather(*(_burst_click(i) for i in range(10)))
    burst_ok = burst_results.count("ok")
    burst_busy = burst_results.count("busy")

    # 场景 3：双 Worker 实例同时并发巡检相同 10 个脏用户，验证 worker:lock 防重入且无重复提取
    sample_uids = [1000 + i for i in range(10)]
    old_naive = (utcnow() - timedelta(minutes=30)).astimezone(timezone.utc).replace(tzinfo=None)
    async with session_scope() as session:
        await session.execute(
            update(CoachConversation)
            .where(CoachConversation.user_id.in_(sample_uids))
            .values(last_message_at=old_naive)
        )
    for uid in sample_uids:
        await mark_user_dirty(uid, ready_at=0.0)

    stage1_calls = 0

    async def _mock_lifecycle_llm(sys_p: str, usr_p: str, max_tok: int):
        nonlocal stage1_calls
        await asyncio.sleep(0.03)
        if "Stage 1" in sys_p:
            stage1_calls += 1
            return {
                "candidates": [{"type": "profile", "title": "夜跑与游泳偏好", "body": "平时夜跑周末游泳"}],
                "health_signals": [],
                "session_summary": "压测摘要",
            }
        return {"ops": [{"op": "add", "type": "profile", "title": "夜跑与游泳偏好", "body": "平时夜跑周末游泳"}]}

    w1, w2 = await asyncio.gather(
        run_lifecycle_pass(max_concurrency=4, user_timeout=10.0, llm_caller=_mock_lifecycle_llm),
        run_lifecycle_pass(max_concurrency=4, user_timeout=10.0, llm_caller=_mock_lifecycle_llm),
    )

    sample_msgs = await list_messages(1000, conv_ids[0], limit=10)
    final_checked_out = checked_out_connections()

    await close_redis()
    await close_db()

    ordered = sorted(latencies_ms)
    p95 = ordered[int(len(ordered) * 0.95) - 1]
    report = {
        "concurrentUsers": user_count,
        "turnsPerUser": 2,
        "totalChatWallMs": wall_chat_ms,
        "user2TurnMedianMs": round(statistics.median(latencies_ms), 1),
        "user2TurnP95Ms": round(p95, 1),
        "sampleUserMsgCount": len(sample_msgs),
        "burstSameConvOk": burst_ok,
        "burstSameConvBlocked": burst_busy,
        "dualWorkerExtractedSum": w1["extracted"] + w2["extracted"],
        "dualWorkerConsolidatedSum": w1["consolidated"] + w2["consolidated"],
        "stage1LlmCallCount": stage1_calls,
        "peakCheckedOutConns": peak_checked_out,
        "finalCheckedOutConns": final_checked_out,
    }
    assert len(sample_msgs) == 4
    assert burst_ok == 1 and burst_busy == 9
    assert report["dualWorkerExtractedSum"] == 10 and stage1_calls == 10
    assert report["dualWorkerConsolidatedSum"] == 10
    assert final_checked_out == 0
    return report


if __name__ == "__main__":
    out = asyncio.run(run_benchmark())
    print(json.dumps(out, ensure_ascii=False, indent=2))
