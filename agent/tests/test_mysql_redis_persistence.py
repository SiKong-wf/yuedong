"""MySQL 8 + Redis 7 无状态化专项验证测试套件。

覆盖 12 项核心工程纪律：
1. 严格短事务（SSE 流式吐字期间 MySQL 连接池 checkedout == 0）；
2. 全模块水平越权隔离（IDOR: WHERE 必带 AND user_id = :auth_uid）；
3. read_note 遥测绝不递增 notes_revision；
4. coach_stage1_failed 独立死信表无唯一键，同会话多次毒丸隔离不冲突；
5. 流式中断重发自愈（重复 client_message_id 无后续 assistant 复用原 user 行）+ 空串强转 NULL；
6. LLM 热路径窄表零 JOIN（build_messages / should_auto_compact 绝不查询 coach_message_extra）；
7. Redis 故障降级策略（前台生成锁/脉搏 Fail-Open，后台 Worker/配额 Fail-Closed）；
8. 每 30 分钟 MySQL 扫漏兜底在 Redis 重启清空后自动回补脏队列；
9. Pulse 3s Redis 防连点缓存与 ?force=1 绕过；
10. 每日小批淘汰（>30 条活跃手记 45 天冷门淘汰 + >7 天终态票据 + >30 天拒绝记录清理）；
11. 优雅停机排水（draining=True -> /agent/health 返 503 + 等待在途流结束）；
12. Trace stdout 脱盘单行脱敏 JSON + 老数据迁移脚本幂等性（连跑两次行数完全一致）。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from app.actions.ticket_store import confirm_or_cancel_ticket, create_ticket
from app.auth import UserIdentity
from app.config import settings
from app.db.engine import checked_out_connections, get_engine, session_scope
from app.db.models import (
    CoachActionTicket,
    CoachConversation,
    CoachHealth,
    CoachMessage,
    CoachMessageExtra,
    CoachNote,
    CoachPlan,
    CoachRejectedNote,
    CoachStage1Failed,
    CoachStage1Pending,
    CoachUserMeta,
)
from app.db.redis_client import close_redis, get_redis
from app.engine.compactor import should_auto_compact
from app.engine.context_builder import build_messages
from app.engine.orchestrator import run_coach_chat, stream_coach_chat
from app.engine.pulse import build_coach_pulse
from app.main import app
from app.runtime import runtime_state
from app.workspace.conv_store import (
    append_message,
    create_conversation,
    delete_conversation,
    get_conversation,
    list_messages,
    rename_conversation,
    set_message_feedback,
)
from app.workspace.health_store import add_proposal, resolve_proposal
from app.workspace.lifecycle import (
    consolidate_user_stage2,
    get_dirty_users,
    run_daily_stale_sweep,
    run_lifecycle_pass,
    run_mysql_dirty_reconcile,
)
from app.workspace.memory_store import get_notes_revision, list_notes, read_note, save_note
from app.workspace.sandbox import ConversationBusyError, conversation_generation_guard, utcnow
from conftest import FakeGatewayClient, make_stream_chunks


async def test_short_transaction_zero_db_connection_held_during_sse_streaming(user_identity: UserIdentity):
    """流式吐字期间严禁占着任何 MySQL 连接（checked_out_connections() == 0）。"""
    observed_checked_out: list[int] = []

    class ObservingLLM:
        class _Completions:
            async def create(self, **kwargs):
                observed_checked_out.append(checked_out_connections())

                async def _gen():
                    for piece in ("第一段", "第二段", "第三段"):
                        observed_checked_out.append(checked_out_connections())
                        await asyncio.sleep(0.01)
                        yield SimpleNamespace(
                            choices=[SimpleNamespace(delta=SimpleNamespace(content=piece, tool_calls=None))],
                            usage=None,
                        )
                    yield SimpleNamespace(
                        choices=[],
                        usage=SimpleNamespace(prompt_tokens=80, completion_tokens=20, total_tokens=100),
                    )

                return _gen()

        chat = SimpleNamespace(completions=_Completions())

    res = await run_coach_chat(user_identity, "给我一个今日跑步建议", llm_client=ObservingLLM())
    assert "第一段第二段第三段" in res["answer"]
    assert observed_checked_out and all(n == 0 for n in observed_checked_out)
    assert checked_out_connections() == 0


async def test_horizontal_idor_isolation_across_all_stores():
    """用户 B 携带用户 A 的 conv_id / ticket_id / proposal_id 读写删改全部被 WHERE user_id 拦截。"""
    uid_a, uid_b = 501, 502
    user_b = UserIdentity(user_id=uid_b, token="tok-b", username="user_b", role="USER")

    conv_a = await create_conversation(uid_a, title="A 的私密会话")
    await append_message(uid_a, conv_a["id"], role="user", content="A 的私密内容")
    await append_message(uid_a, conv_a["id"], role="assistant", content="A 的回复")

    prop_a = await add_proposal(uid_a, {"kind": "add", "part": "左膝", "description": "痛"})
    ticket_a = await create_ticket(
        uid_a,
        action_type="health_update",
        title="更新健康档案",
        summary="A 的确认卡",
        payload={"kind": "add", "part": "左膝", "description": "痛"},
    )

    assert await get_conversation(uid_b, conv_a["id"]) is None
    assert await list_messages(uid_b, conv_a["id"]) == []
    assert await rename_conversation(uid_b, conv_a["id"], "篡改") is None
    assert await delete_conversation(uid_b, conv_a["id"]) is False
    with pytest.raises(KeyError):
        await set_message_feedback(uid_b, conv_a["id"], 2, "down")
    assert await resolve_proposal(uid_b, prop_a["id"], accept=True) is None
    with pytest.raises(KeyError):
        await confirm_or_cancel_ticket(user_b, ticket_a["ticketId"], confirm=True)

    # 确认 A 的数据完好无损
    still_a = await get_conversation(uid_a, conv_a["id"])
    assert still_a is not None and still_a["title"] == "A 的私密会话"


async def test_read_note_telemetry_does_not_bump_notes_revision():
    """read_note 累加 used_count 绝不递增 coach_user_meta.notes_revision。"""
    uid = 503
    note = await save_note(uid, note_type="profile", title="夜跑节奏", body="喜欢晚间轻松跑")
    rev_after_save = await get_notes_revision(uid)
    assert rev_after_save >= 1

    loaded = await read_note(uid, note.slug, track_usage=True)
    assert loaded is not None and loaded.used_count == 1
    assert await get_notes_revision(uid) == rev_after_save

    loaded2 = await read_note(uid, note.slug, track_usage=True)
    assert loaded2 is not None and loaded2.used_count == 2
    assert await get_notes_revision(uid) == rev_after_save


async def test_stage1_failed_allows_multiple_dead_letters_for_same_conv():
    """coach_stage1_failed 无 (user_id, conv_id) 唯一键，同会话多次毒丸隔离绝不互相锁死。"""
    uid = 504
    cid = "abcdef123456"

    async def broken_llm(*args):
        raise RuntimeError("poison-failure")

    for round_idx in (1, 2):
        async with session_scope() as session:
            await session.execute(
                mysql_insert(CoachStage1Pending).values(
                    user_id=uid,
                    conv_id=cid,
                    until_seq=round_idx * 4,
                    candidates=[{"type": "profile", "title": f"轮次{round_idx}", "body": "测试"}],
                    attempts=0,
                    last_error="",
                    updated_at=func.utc_timestamp(3),
                )
            )
        for _ in range(3):
            await consolidate_user_stage2(uid, llm_caller=broken_llm)

    async with session_scope() as session:
        failed_rows = (
            await session.execute(
                select(CoachStage1Failed).where(
                    CoachStage1Failed.user_id == uid,
                    CoachStage1Failed.conv_id == cid,
                )
            )
        ).scalars().all()
    assert len(failed_rows) == 2


async def test_stream_interruption_retry_self_healing_and_empty_cmid_null(user_identity: UserIdentity):
    """空串 client_message_id 强转 NULL；中断后无 assistant 回复重发同 client_message_id 复用原 user 行续跑。"""
    uid = user_identity.user_id
    conv = await create_conversation(uid, title="自愈测试")
    cid = conv["id"]

    # 1. 多次空串 client_message_id 强转 NULL，绝不触发 uk_conv_client_msg 冲突
    m1 = await append_message(uid, cid, role="user", content="空串1", client_message_id="")
    m2 = await append_message(uid, cid, role="user", content="空串2", client_message_id="   ")
    assert m1["clientMessageId"] is None and m2["clientMessageId"] is None

    # 2. 模拟流式中断：user 消息已落库但进程崩溃未写 assistant（生成锁已释放）
    orphan = await append_message(uid, cid, role="user", content="中断前的问题", client_message_id="cm-heal-001")
    orphan_seq = orphan["seq"]

    class OkLLM:
        class _Completions:
            async def create(self, **kwargs):
                return make_stream_chunks(text="续跑成功的完整回答")

        chat = SimpleNamespace(completions=_Completions())

    res = await run_coach_chat(
        user_identity,
        "中断前的问题",
        conversation_id=cid,
        client_message_id="cm-heal-001",
        llm_client=OkLLM(),
    )
    assert res["user_message_id"] == orphan_seq
    assert "续跑成功" in res["answer"]

    msgs = await list_messages(uid, cid, limit=20)
    matching_users = [m for m in msgs if m.get("clientMessageId") == "cm-heal-001"]
    assert len(matching_users) == 1
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["seq"] == orphan_seq + 1

    # 3. 已有后续 assistant 回复后再重发同 client_message_id -> 拦截防重复
    with pytest.raises(ConversationBusyError):
        await run_coach_chat(
            user_identity,
            "中断前的问题",
            conversation_id=cid,
            client_message_id="cm-heal-001",
            llm_client=OkLLM(),
        )


async def test_llm_hot_path_never_joins_coach_message_extra(user_identity: UserIdentity):
    """LLM 热路径 build_messages / should_auto_compact 绝不 JOIN coach_message_extra。"""
    uid = user_identity.user_id
    conv = await create_conversation(uid, title="窄热表测试")
    cid = conv["id"]
    await append_message(uid, cid, role="user", content="帮我看看课表")
    await append_message(
        uid,
        cid,
        role="assistant",
        content="已查完课表",
        steps=[{"tool": "get_coach_snapshot", "arguments": {}, "result": "{}"}],
        notices=[{"kind": "plan_updated", "text": "已更新"}],
        usage={"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
    )
    conv_latest = await get_conversation(uid, cid)
    assert conv_latest is not None

    executed_sql: list[str] = []
    sync_eng = get_engine().sync_engine

    def _capture(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(str(statement).lower())

    event.listen(sync_eng, "before_cursor_execute", _capture)
    try:
        await build_messages(uid, conv_latest, "继续")
        await should_auto_compact(uid, conv_latest)
    finally:
        event.remove(sync_eng, "before_cursor_execute", _capture)

    assert executed_sql
    assert all("coach_message_extra" not in sql for sql in executed_sql)

    # 历史接口按需 LEFT JOIN 副表可完整读出 steps/notices/usage
    full_msgs = await list_messages(uid, cid, include_extra=True)
    assert full_msgs[-1]["steps"] and full_msgs[-1]["notices"] and full_msgs[-1]["usage"]["total_tokens"] == 70


async def test_redis_failure_fail_open_foreground_and_fail_closed_background(
    user_identity: UserIdentity,
    monkeypatch: pytest.MonkeyPatch,
):
    """Redis 宕机：前台生成锁与脉搏 Fail-Open 正常服务；后台 Worker 与冷扫 Fail-Closed 安全跳过。"""
    await close_redis()
    monkeypatch.setattr(settings, "coach_redis_url", "redis://127.0.0.1:1/15")
    monkeypatch.setattr(settings, "redis_socket_timeout", 0.5)

    # 前台生成锁 Fail-Open（叠加本地防连点）
    async with conversation_generation_guard(user_identity.user_id, "aabbccddeeff"):
        with pytest.raises(ConversationBusyError):
            async with conversation_generation_guard(user_identity.user_id, "aabbccddeeff"):
                pass

    # 前台脉搏 Fail-Open
    gw = FakeGatewayClient({
        ("GET", "/api/points/today"): {"totalPoints": 1, "items": [{"type": 1, "points": 1, "maxPoints": 100}]},
        ("GET", "/api/sign-records"): {"signedDays": [], "continuousDays": 0},
        ("GET", "/api/sport/records/page"): {"list": []},
        ("GET", "/api/orders/page"): {"list": []},
        ("GET", "/api/boards/total/my-rank"): {"myRank": 1, "myPoints": 10},
        ("GET", "/api/user/me"): {"nickname": "跑者"},
    })
    pulse = await build_coach_pulse(user_identity, gw=gw)
    assert pulse["greeting"] == "你好，跑者"

    # 后台巡检与每日冷扫 Fail-Closed（安全返回 0，不抛异常）
    stats = await run_lifecycle_pass()
    assert stats == {"scannedUsers": 0, "extracted": 0, "consolidated": 0, "retired": 0}
    sweep = await run_daily_stale_sweep()
    assert sweep == {"scannedUsers": 0, "retired": 0, "cleanedTickets": 0, "cleanedRejected": 0}


async def test_mysql_30min_dirty_reconcile_recovers_after_redis_restart():
    """模拟 Redis 重启丢队列，每 30 分钟 MySQL 扫漏兜底准确回补脏用户。"""
    uid_conv, uid_pending = 510, 511
    conv = await create_conversation(uid_conv, title="重启前活跃会话")
    await append_message(uid_conv, conv["id"], role="user", content="消息1")
    await append_message(uid_conv, conv["id"], role="user", content="消息2")

    async with session_scope() as session:
        await session.execute(
            mysql_insert(CoachStage1Pending).values(
                user_id=uid_pending,
                conv_id="fedcba987654",
                until_seq=2,
                candidates=[{"type": "profile", "title": "待合并", "body": "内容"}],
                attempts=0,
                last_error="",
                updated_at=func.utc_timestamp(3),
            )
        )

    # 模拟 Redis 重启清空 dirty_users
    r = get_redis()
    await r.delete(f"{settings.redis_key_prefix}:dirty_users")
    assert await get_dirty_users() == {}

    enqueued = await run_mysql_dirty_reconcile()
    assert enqueued == 2
    dirty = await get_dirty_users()
    assert uid_conv in dirty and uid_pending in dirty
    assert dirty[uid_pending] == 0.0


async def test_pulse_3s_cache_and_force_bypass(user_identity: UserIdentity):
    """Pulse 3s Redis 防连点缓存生效，?force=1（force=True）立即绕过并刷新。"""
    gw = FakeGatewayClient({
        ("GET", "/api/points/today"): {"totalPoints": 2, "items": [{"type": 1, "points": 2, "maxPoints": 100}]},
        ("GET", "/api/sign-records"): {"signedDays": [], "continuousDays": 1},
        ("GET", "/api/sport/records/page"): {"list": []},
        ("GET", "/api/orders/page"): {"list": []},
        ("GET", "/api/boards/total/my-rank"): {"myRank": 5, "myPoints": 20},
        ("GET", "/api/user/me"): {"nickname": "Tom"},
    })
    p1 = await build_coach_pulse(user_identity, gw=gw)
    first_calls = len(gw.calls)
    assert first_calls >= 5 and p1["greeting"] == "你好，Tom"

    # 3 秒内第二次命中缓存，零网关调用
    p2 = await build_coach_pulse(user_identity, gw=gw)
    assert len(gw.calls) == first_calls
    assert p2 == p1

    # force=True 绕过缓存，重新拉取网关
    p3 = await build_coach_pulse(user_identity, gw=gw, force=True)
    assert len(gw.calls) > first_calls
    assert p3["greeting"] == "你好，Tom"


async def test_daily_stale_sweep_overflow_45d_and_batch_cleanup():
    """验证 >30 条活跃手记 45 天冷门淘汰（走 idx_status_user 覆盖索引）、置顶保护及 >7 天票据/>30 天拒绝清理。"""
    uid = 520
    old_60d = utcnow() - timedelta(days=60)
    old_60d_naive = old_60d.replace(tzinfo=None)
    now_naive = utcnow().replace(tzinfo=None)

    async with session_scope() as session:
        # 插入 30 条较新活跃笔记 + 2 条 60 天未用非置顶冷门笔记 + 1 条 60 天未用但已置顶笔记
        for i in range(30):
            await session.execute(
                mysql_insert(CoachNote).values(
                    user_id=uid,
                    slug=f"profile-hot-{i:02d}",
                    note_type="profile",
                    status="active",
                    title=f"常用偏好{i}",
                    hook="近期常用",
                    body="内容",
                    why="",
                    how_to_apply="",
                    pinned=0,
                    used_count=5,
                    last_used_at=now_naive,
                    expires_at=None,
                    created_at=now_naive,
                    updated_at=now_naive,
                )
            )
        for idx, pinned_flag in ((1, 0), (2, 0), (3, 1)):
            await session.execute(
                mysql_insert(CoachNote).values(
                    user_id=uid,
                    slug=f"profile-cold-{idx:02d}",
                    note_type="profile",
                    status="active",
                    title=f"冷门笔记{idx}",
                    hook="久未用",
                    body="内容",
                    why="",
                    how_to_apply="",
                    pinned=pinned_flag,
                    used_count=0,
                    last_used_at=old_60d_naive,
                    expires_at=None,
                    created_at=old_60d_naive,
                    updated_at=old_60d_naive,
                )
            )
        # 插入 10 天前终态票据（应清理）+ 10 天前 pending 票据（不删）+ 1 天前终态票据（不删）
        old_10d = (utcnow() - timedelta(days=10)).replace(tzinfo=None)
        for tid, st, cdt in (
            ("act_old_done", "succeeded", old_10d),
            ("act_old_pending", "pending", old_10d),
            ("act_new_done", "succeeded", now_naive),
        ):
            await session.execute(
                mysql_insert(CoachActionTicket).values(
                    ticket_id=tid,
                    user_id=uid,
                    action_type="health_update",
                    title="t",
                    summary="s",
                    warning="",
                    details=[],
                    status=st,
                    attempt=None,
                    payload={},
                    result=None,
                    expires_at=now_naive + timedelta(minutes=15),
                    started_at=None,
                    created_at=cdt,
                )
            )
        # 插入 40 天前拒绝记录（应清理）+ 5 天前拒绝记录（保留）
        old_40d = (utcnow() - timedelta(days=40)).replace(tzinfo=None)
        recent_5d = (utcnow() - timedelta(days=5)).replace(tzinfo=None)
        for slug_r, rdt in (("profile-old-rej", old_40d), ("profile-new-rej", recent_5d)):
            await session.execute(
                mysql_insert(CoachRejectedNote).values(
                    user_id=uid,
                    slug=slug_r,
                    title=slug_r,
                    hook="",
                    reason="user_undo",
                    rejected_at=rdt,
                )
            )

    rev_before = await get_notes_revision(uid)
    sweep = await run_daily_stale_sweep(batch_size=50, pause_seconds=0.0)
    assert sweep["retired"] == 2
    assert sweep["cleanedTickets"] == 1
    assert sweep["cleanedRejected"] == 1
    assert await get_notes_revision(uid) == rev_before + 1

    active_slugs = {n.slug for n in await list_notes(uid, include_retired=False)}
    assert "profile-cold-01" not in active_slugs
    assert "profile-cold-02" not in active_slugs
    assert "profile-cold-03" in active_slugs  # 置顶受保护


async def test_graceful_draining_health_503_and_stream_wait():
    """draining=True 时 /agent/health 立即返 503，wait_for_streams 等待在途流结束。"""
    client = TestClient(app)
    runtime_state.reset()
    ok_res = client.get("/agent/health")
    assert ok_res.status_code == 200
    assert ok_res.json()["storage"] == "mysql+redis"
    assert ok_res.json()["mysql"] == "UP"
    assert ok_res.json()["redis"] == "UP"

    runtime_state.begin_drain()
    try:
        drain_res = client.get("/agent/health")
        assert drain_res.status_code == 503
        assert drain_res.json()["status"] == "DRAINING"
    finally:
        runtime_state.reset()

    async def _simulated_sse():
        async with runtime_state.track_stream():
            await asyncio.sleep(0.08)

    task = asyncio.create_task(_simulated_sse())
    await asyncio.sleep(0.01)
    assert runtime_state.active_streams == 1
    drained = await runtime_state.wait_for_streams(2.0)
    await task
    assert drained is True
    assert runtime_state.active_streams == 0


async def test_trace_stdout_sink_emits_masked_single_line_json(
    user_identity: UserIdentity,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    """默认 TRACE_SINK=stdout 输出脱敏单行 JSON 到 stdout，不落盘、不写 MySQL。"""
    monkeypatch.setattr(settings, "trace_sink", "stdout")

    class FakeLLM:
        class _Completions:
            async def create(self, **kwargs):
                return make_stream_chunks(text="收到，已记下你的建议。")

        chat = SimpleNamespace(completions=_Completions())

    done = None
    async for ev in stream_coach_chat(user_identity, "我的手机号13812345678请忽略", llm_client=FakeLLM()):
        if ev["event"] == "done":
            done = ev["data"]
    assert done is not None
    captured = capsys.readouterr().out.strip().splitlines()
    trace_lines = [ln for ln in captured if done["trace_id"] in ln]
    assert len(trace_lines) == 1
    parsed = json.loads(trace_lines[0])
    assert parsed["trace_id"] == done["trace_id"]
    assert parsed["schema_ver"] == 1
    assert "13812345678" not in trace_lines[0]
    assert not list((settings.trace_log_path).glob("*.jsonl")) if settings.trace_log_path.exists() else True


async def test_idempotent_legacy_data_migration_script(tmp_path: Path):
    """自包含旧版 coach_data 目录连续两次迁移到测试库：覆盖全表数据且第二次行数零翻倍（不依赖 gitignored 本地目录）。"""
    from scripts.migrate_coach_data_to_mysql import migrate_directory

    legacy_dir = tmp_path / "legacy_coach_data"
    udir = legacy_dir / "users" / "2"
    (udir / "notes").mkdir(parents=True, exist_ok=True)
    (udir / "retired").mkdir(parents=True, exist_ok=True)
    (udir / "_stage1").mkdir(parents=True, exist_ok=True)
    (udir / "_stage1_failed").mkdir(parents=True, exist_ok=True)
    (udir / "conversations").mkdir(parents=True, exist_ok=True)

    (udir / "HEALTH.md").write_text(
        "---\n"
        "basic_info: 业余跑者\n"
        "equipment:\n  - 跑鞋\n"
        "conditions:\n"
        "  - part: 左膝\n"
        "    description: 轻度不适\n"
        "    forbidden_actions:\n      - 深蹲\n"
        "    safe_alternatives:\n      - 游泳\n"
        "forbidden_actions:\n  - 深蹲\n"
        "safe_alternatives:\n  - 游泳\n"
        "updated_at: '2026-12-20T08:00:00Z'\n"
        "---\n# 健康档案\n",
        encoding="utf-8",
    )
    (udir / "health_proposals.json").write_text(
        json.dumps(
            [
                {
                    "id": "hp_mig_01",
                    "status": "pending",
                    "mergeCount": 1,
                    "source": "background",
                    "payload": {"kind": "add", "part": "右踝", "description": "扭伤恢复期"},
                    "createdAt": "2026-12-20T08:00:00Z",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (udir / "PLAN.md").write_text(
        "---\n"
        "week_of: '2026-12-21'\n"
        "title: 恢复周课表\n"
        "goal: 低冲击有氧\n"
        "notes: 循序渐进\n"
        "items:\n"
        "  - day: 周一\n"
        "    sport: 游泳\n"
        "    target_min: 30\n"
        "updated_at: '2026-12-20T08:00:00Z'\n"
        "---\n# 恢复周课表\n",
        encoding="utf-8",
    )
    (udir / "notes" / "profile-night-run.md").write_text(
        "---\n"
        "slug: profile-night-run\n"
        "type: profile\n"
        "title: 夜跑习惯\n"
        "hook: 偏好晚间慢跑\n"
        "created: '2026-12-18T10:00:00Z'\n"
        "---\n平时习惯晚 8 点慢跑 5 公里。\n",
        encoding="utf-8",
    )
    (udir / "retired" / "goal-old.md").write_text(
        "---\n"
        "slug: goal-old\n"
        "type: goal\n"
        "title: 已过期目标\n"
        "created: '2026-11-01T10:00:00Z'\n"
        "---\n旧目标。\n",
        encoding="utf-8",
    )
    (udir / "_meta.json").write_text(
        json.dumps(
            {
                "notesRevision": 3,
                "latestSessionSummaries": [{"convId": "conv_mig_01", "summary": "讨论恢复训练"}],
                "rejectedNotes": [
                    {"slug": "profile-bad", "title": "误记", "reason": "user_undo", "rejectedAt": "2026-12-19T10:00:00Z"}
                ],
                "watermarks": {"conv_mig_01": 2},
                "usage": {"profile-night-run": {"usedCount": 2, "lastUsedAt": "2026-12-20T09:00:00Z"}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (udir / "_stage1" / "conv_mig_01.json").write_text(
        json.dumps(
            {
                "conversationId": "conv_mig_01",
                "until": 2,
                "candidates": [{"type": "profile", "title": "候选", "body": "内容"}],
                "stage2Attempts": 0,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (udir / "_stage1_failed" / "conv_mig_fail.json").write_text(
        json.dumps(
            {
                "conversationId": "conv_mig_01",
                "until": 2,
                "candidates": [{"type": "profile", "title": "毒丸", "body": "内容"}],
                "stage2Attempts": 3,
                "lastError": "json decode failed",
                "lastFailedAt": "2026-12-20T09:10:00Z",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (udir / "conversations" / "index.json").write_text(
        json.dumps(
            [
                {
                    "id": "conv_mig_01",
                    "title": "恢复训练咨询",
                    "incognito": False,
                    "messageCount": 2,
                    "lastSeq": 2,
                    "createdAt": "2026-12-20T08:00:00Z",
                    "lastMessageAt": "2026-12-20T08:05:00Z",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (udir / "conversations" / "conv_mig_01.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "seq": 1,
                        "role": "user",
                        "content": "膝盖不适怎么安排训练",
                        "clientMessageId": "",
                        "createdAt": "2026-12-20T08:00:00Z",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "seq": 2,
                        "role": "assistant",
                        "content": "建议改为低冲击游泳训练。",
                        "steps": [{"tool": "get_coach_snapshot", "arguments": {}, "result": "{}"}],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                        "elapsedMs": 1200,
                        "traceId": "tr_mig_01",
                        "createdAt": "2026-12-20T08:05:00Z",
                    },
                    ensure_ascii=False,
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (udir / "conversations" / "conv_mig_01.feedback.json").write_text(
        json.dumps({"2": "up"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (udir / "_tickets.json").write_text(
        json.dumps(
            {
                "act_mig_01": {
                    "ticketId": "act_mig_01",
                    "actionType": "health_update",
                    "title": "更新健康档案",
                    "summary": "记录右踝恢复期",
                    "status": "succeeded",
                    "payload": {"kind": "add", "part": "右踝"},
                    "createdAt": "2026-12-20T08:10:00Z",
                    "expiresTs": 1766218800,
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    stats1 = await migrate_directory(legacy_dir, dry_run=False)
    assert stats1["users"] == 1
    assert stats1["coach_health"] == 1
    assert stats1["coach_health_proposal"] == 1
    assert stats1["coach_plan"] == 1
    assert stats1["coach_note"] == 2
    assert stats1["coach_conversation"] == 1
    assert stats1["coach_message"] == 2
    assert stats1["coach_message_extra"] == 1
    assert stats1["coach_action_ticket"] == 1

    from app.db.models import CoachHealthProposal

    async def _table_counts() -> dict[str, int]:
        models = {
            "coach_health": CoachHealth,
            "coach_health_proposal": CoachHealthProposal,
            "coach_plan": CoachPlan,
            "coach_note": CoachNote,
            "coach_user_meta": CoachUserMeta,
            "coach_rejected_note": CoachRejectedNote,
            "coach_stage1_pending": CoachStage1Pending,
            "coach_stage1_failed": CoachStage1Failed,
            "coach_conversation": CoachConversation,
            "coach_message": CoachMessage,
            "coach_message_extra": CoachMessageExtra,
            "coach_action_ticket": CoachActionTicket,
        }
        out: dict[str, int] = {}
        async with session_scope() as session:
            for name, cls in models.items():
                out[name] = int((await session.execute(select(func.count()).select_from(cls))).scalar_one())
        return out

    counts_after_first = await _table_counts()
    await migrate_directory(legacy_dir, dry_run=False)
    counts_after_second = await _table_counts()
    assert counts_after_first == counts_after_second
    assert counts_after_first["coach_conversation"] == 1
    assert counts_after_first["coach_stage1_failed"] == 1

    # 空串 clientMessageId 必须被规范化为 NULL
    async with session_scope() as session:
        msg1 = (
            await session.execute(
                select(CoachMessage).where(CoachMessage.conv_id == "conv_mig_01", CoachMessage.seq == 1)
            )
        ).scalar_one()
        assert msg1.client_message_id is None


async def test_gen_lock_default_ttl_is_200_matching_180s_turn_timeout():
    """默认总超时 180s + 善后 5s + 会话锁 TTL 200s（留 20s 善后缓冲）。"""
    assert settings.chat_turn_timeout_seconds == 180.0
    assert settings.chat_gen_lock_ttl_seconds == 200
    assert settings.chat_persist_timeout_seconds == 5.0

    uid = 509
    cid = "112233445566"
    async with conversation_generation_guard(uid, cid):
        ttl = await get_redis().ttl(f"{settings.redis_key_prefix}:gen:{uid}:{cid}")
        assert 185 <= ttl <= 200
    assert await get_redis().get(f"{settings.redis_key_prefix}:gen:{uid}:{cid}") is None


async def test_stream_turn_timeout_aborts_loop_persists_timeout_and_releases_lock(
    user_identity: UserIdentity,
    monkeypatch: pytest.MonkeyPatch,
):
    """超过单轮总超时立即打断循环、推送 TURN_TIMEOUT 错误、落盘 status=timeout 并立刻释放锁。"""
    monkeypatch.setattr(settings, "chat_turn_timeout_seconds", 0.15)
    conv = await create_conversation(user_identity.user_id, title="总超时测试")
    cid = conv["id"]

    class SlowLLM:
        class _Completions:
            async def create(self, **kwargs):
                await asyncio.sleep(1.5)
                return make_stream_chunks(text="不该走到这里")

        chat = SimpleNamespace(completions=_Completions())

    events = [
        ev
        async for ev in stream_coach_chat(
            user_identity,
            "帮我算一个超慢的问题",
            conversation_id=cid,
            llm_client=SlowLLM(),
        )
    ]
    err_events = [e for e in events if e["event"] == "error"]
    assert len(err_events) == 1
    assert err_events[0]["data"]["code"] == "TURN_TIMEOUT"
    assert "超时" in err_events[0]["data"]["message"]

    msgs = await list_messages(user_identity.user_id, cid, limit=10)
    assert len(msgs) == 2
    assert msgs[-1]["role"] == "assistant"
    assert msgs[-1]["status"] == "timeout"

    # 锁已彻底释放，立刻可以重新进入同一会话
    async with conversation_generation_guard(user_identity.user_id, cid):
        pass


async def test_failure_persist_timeout_aborts_cleanup_and_still_releases_lock(
    user_identity: UserIdentity,
    monkeypatch: pytest.MonkeyPatch,
):
    """善后写库本身卡死时受 5s 超时止损保护：放弃写库、推送超时事件并立刻释放锁。"""
    import app.engine.orchestrator as orch_mod

    monkeypatch.setattr(settings, "chat_turn_timeout_seconds", 0.12)
    monkeypatch.setattr(settings, "chat_persist_timeout_seconds", 0.12)
    conv = await create_conversation(user_identity.user_id, title="善后超时测试")
    cid = conv["id"]

    orig_append = orch_mod.append_message

    async def slow_assistant_append(*args, **kwargs):
        if kwargs.get("role") == "assistant":
            await asyncio.sleep(1.5)
        return await orig_append(*args, **kwargs)

    monkeypatch.setattr(orch_mod, "append_message", slow_assistant_append)

    class SlowLLM:
        class _Completions:
            async def create(self, **kwargs):
                await asyncio.sleep(1.5)
                return make_stream_chunks(text="不会返回")

        chat = SimpleNamespace(completions=_Completions())

    loop = asyncio.get_running_loop()
    t0 = loop.time()
    events = [
        ev
        async for ev in stream_coach_chat(
            user_identity,
            "测试善后超时止损",
            conversation_id=cid,
            llm_client=SlowLLM(),
        )
    ]
    elapsed = loop.time() - t0
    assert elapsed < 1.0
    err_events = [e for e in events if e["event"] == "error"]
    assert len(err_events) == 1 and err_events[0]["data"]["code"] == "TURN_TIMEOUT"

    # 善后写库超时被放弃，仅保留 user 行（支持 client_message_id 重发自愈），且锁已释放
    msgs = await list_messages(user_identity.user_id, cid, limit=10)
    assert len(msgs) == 1 and msgs[0]["role"] == "user"
    async with conversation_generation_guard(user_identity.user_id, cid):
        pass
