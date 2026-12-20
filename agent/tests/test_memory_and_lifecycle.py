"""测试文件级记忆仓：目录自动重建、真引用遥测、过期淡出/恢复、歧义遗忘与两阶段闲置整合。"""

from datetime import timedelta

from app.workspace.conv_store import append_message, create_conversation
from app.workspace.health_store import list_proposals, read_health
from app.workspace.lifecycle import consolidate_user_stage2, extract_session_stage1
from app.workspace.memory_store import (
    forget_by_query,
    list_notes,
    read_index,
    read_note,
    restore_note,
    retire_stale_notes,
    save_note,
    search_notes,
    toggle_pin,
)
from app.workspace.sandbox import utcnow


async def test_memory_index_telemetry_retire_and_restore():
    uid = 10
    n1 = await save_note(
        uid,
        note_type="feedback",
        title="工作日早间禁排课",
        hook="早上要送娃",
        body="工作日早上 9 点前不能排课",
        why="用户说7点半要送孩子",
        how_to_apply="工作日只排 19:30 后",
    )
    past = (utcnow() - timedelta(days=2)).strftime("%Y-%m-%d")
    n2 = await save_note(
        uid,
        note_type="episode",
        title="上周出差住酒店",
        hook="无器械",
        body="出差期间只能徒手练",
        expires=past,
    )

    # 读目录不增加 used_count
    idx_text = read_index(uid)
    assert n1.slug in idx_text
    assert n2.slug in idx_text
    assert list_notes(uid)[0].used_count == 0

    # 只有 read_note 才真实累加 used_count
    loaded = await read_note(uid, n1.slug, track_usage=True)
    assert loaded is not None and loaded.used_count == 1
    loaded2 = await read_note(uid, n1.slug, track_usage=True)
    assert loaded2 is not None and loaded2.used_count == 2

    # 过期 episode 自动移入 retired/，目录不再出现，但 search_notes 仍可检索且能一键恢复
    retired = await retire_stale_notes(uid)
    assert n2.slug in retired
    assert n2.slug not in read_index(uid)
    assert any(item["slug"] == n2.slug and item["status"] == "retired" for item in search_notes(uid, "出差"))

    restored = await restore_note(uid, n2.slug)
    assert restored is True
    assert n2.slug in read_index(uid)

    # 置顶测试
    pinned = await toggle_pin(uid, n1.slug, True)
    assert pinned is not None and pinned.pinned is True
    assert "★" in read_index(uid)


async def test_forget_ambiguous_returns_candidates_without_silent_delete():
    uid = 11
    await save_note(uid, note_type="goal", title="春季跑步目标", body="完成 10 公里跑步")
    await save_note(uid, note_type="episode", title="跑步小腿酸痛", body="昨天跑步后右小腿发紧")

    res = await forget_by_query(uid, "忘掉跑步")
    assert res["status"] == "ambiguous"
    assert len(res["candidates"]) == 2
    assert len(list_notes(uid)) == 2


async def test_two_stage_lifecycle_routes_health_signals_only_to_proposals():
    uid = 12
    conv = await create_conversation(uid, title="复盘")
    await append_message(uid, conv["id"], role="user", content="我昨天跑完左脚踝有点隐隐作痛")
    await append_message(uid, conv["id"], role="assistant", content="先暂停高冲击跑步并冰敷观察")
    await append_message(uid, conv["id"], role="user", content="好的，另外以后给我排计划直接用表格别太啰嗦")
    await append_message(uid, conv["id"], role="assistant", content="收到，以后计划都用简洁表格")

    async def fake_stage1(system_prompt: str, user_prompt: str, max_tokens: int):
        return {
            "candidates": [
                {
                    "type": "feedback",
                    "title": "偏好表格简洁课表",
                    "hook": "讨厌长篇废话",
                    "body": "用户偏好直接用表格呈现训练计划",
                    "why": "用户说以后排计划直接用表格别太啰嗦",
                    "how_to_apply": "输出训练计划时一律采用精简 Markdown 表格",
                    "expires": None,
                }
            ],
            "health_signals": [
                {
                    "kind": "add",
                    "part": "左脚踝",
                    "description": "跑后隐隐作痛",
                    "forbidden_actions": ["跳绳"],
                    "safe_alternatives": ["游泳"],
                }
            ],
            "session_summary": "用户反馈跑后左脚踝微痛，并明确要求计划用简洁表格",
        }

    async def fake_stage2(system_prompt: str, user_prompt: str, max_tokens: int):
        return {
            "ops": [
                {
                    "op": "add",
                    "type": "feedback",
                    "title": "偏好表格简洁课表",
                    "hook": "讨厌长篇废话",
                    "body": "用户偏好直接用表格呈现训练计划",
                    "why": "用户说以后排计划直接用表格别太啰嗦",
                    "how_to_apply": "输出训练计划时一律采用精简 Markdown 表格",
                }
            ]
        }

    s1 = await extract_session_stage1(uid, conv["id"], llm_caller=fake_stage1)
    assert s1 is not None
    # 健康信号绝不直接写进 HEALTH.md，只进待确认提案
    assert read_health(uid).conditions == []
    assert len(list_proposals(uid)) == 1

    applied = await consolidate_user_stage2(uid, llm_caller=fake_stage2)
    assert applied == 1
    assert "偏好表格简洁课表" in read_index(uid)


async def test_bm25_notes_search_and_daily_extraction_quota(monkeypatch):
    """验证升级后的 BM25 手记检索与后台 Stage1 每日抽取配额护栏。"""
    from app.config import settings

    uid = 13
    await save_note(uid, note_type="profile", title="膝盖护具偏好", hook="只用髌骨带", body="跑步时习惯戴轻量髌骨减压带")
    await save_note(uid, note_type="goal", title="十公里配速目标", hook="秋赛破50分", body="希望三个月内把10公里跑进50分钟")
    await save_note(uid, note_type="episode", title="本周加班晚睡", hook="晚上9点后才有空", body="近期项目上线，工作日只有晚上能做居家拉伸")

    hits = search_notes(uid, "髌骨带护膝")
    assert hits and hits[0]["title"] == "膝盖护具偏好"

    # 日配额设为 1：第一条会话抽取成功，第二条会话被配额拦截
    monkeypatch.setattr(settings, "memory_daily_max_extractions_per_user", 1)
    c1 = await create_conversation(uid, title="会话1")
    c2 = await create_conversation(uid, title="会话2")
    for cid in (c1["id"], c2["id"]):
        await append_message(uid, cid, role="user", content="我喜欢晚上游泳")
        await append_message(uid, cid, role="assistant", content="收到")

    async def fake_s1(*args):
        return {"candidates": [], "health_signals": [], "session_summary": "简述"}

    r1 = await extract_session_stage1(uid, c1["id"], llm_caller=fake_s1)
    r2 = await extract_session_stage1(uid, c2["id"], llm_caller=fake_s1)
    assert r1 is not None
    assert r2 is None
