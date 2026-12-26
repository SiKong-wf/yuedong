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


async def test_stage1_accepts_equipment_signals_and_skips_noop_duplicates():
    """后台 Stage 1 放行纯器械/基础画像净变更信号，同时跳过与现有 HEALTH.md 无变化的冗余提案。"""
    from app.workspace.health_store import resolve_proposal, save_health

    uid = 14
    await save_health(uid, basic_info="176cm 74kg", equipment=["哑铃", "动感单车"])
    conv = await create_conversation(uid, title="器械变更")
    await append_message(uid, conv["id"], role="user", content="我家里还是有哑铃，另外动感单车卖了，新买了个壶铃")
    await append_message(uid, conv["id"], role="assistant", content="收到，后面我会按壶铃和哑铃来安排")

    async def fake_stage1(system_prompt: str, user_prompt: str, max_tokens: int):
        return {
            "candidates": [],
            "health_signals": [
                # 1. 已存在的哑铃 -> 无净变化，应被跳过
                {"kind": "update", "equipment": ["哑铃"]},
                # 2. 相同 basic_info + 不存在的待移除器械 -> 无净变化，应被跳过
                {"kind": "update", "basic_info": "176cm 74kg", "remove_equipment": ["划船机"]},
                # 3. 纯器械增删（无 part/description）-> 有净变化，应放行写入待确认提案
                {"kind": "update", "equipment": ["壶铃"], "remove_equipment": ["动感单车"]},
            ],
            "session_summary": "用户更新了家用器械清单",
        }

    res = await extract_session_stage1(uid, conv["id"], llm_caller=fake_stage1)
    assert res is not None

    proposals = list_proposals(uid)
    assert len(proposals) == 1
    assert proposals[0]["payload"]["equipment"] == ["壶铃"]
    assert proposals[0]["payload"]["remove_equipment"] == ["动感单车"]

    # 接受提案后，HEALTH.md 正确新增壶铃并移除动感单车
    resolved = await resolve_proposal(uid, proposals[0]["id"], accept=True)
    assert resolved is not None and resolved["status"] == "confirmed"
    assert read_health(uid).equipment == ["哑铃", "壶铃"]


async def test_stage2_cleans_stage1_on_deterministic_skips_and_quarantines_poison_pill():
    """P0-1：确定性跳过（Hook2 拦截/无效 retire）应正常消费清理 _stage1；连续瞬时失败 3 次移入 _stage1_failed 隔离。"""
    from app.workspace.sandbox import atomic_write_json, safe_join

    uid = 15
    stage1_file = safe_join(uid, "_stage1", "conv_skip.json")
    atomic_write_json(
        stage1_file,
        {
            "conversationId": "conv_skip",
            "until": 4,
            "candidates": [{"type": "profile", "title": "夜跑偏好", "body": "喜欢晚上跑"}],
        },
    )

    async def fake_mixed_ops(system_prompt: str, user_prompt: str, max_tokens: int):
        return {
            "ops": [
                # 1. 合法 add
                {"op": "add", "type": "profile", "title": "夜跑偏好", "body": "用户喜欢晚上跑步"},
                # 2. 被 Hook 2 拦截（含动态积分）-> 确定性跳过
                {"op": "add", "type": "profile", "title": "积分记录", "body": "今日积分 88 分"},
                # 3. 不存在的 retire slug -> 确定性跳过
                {"op": "retire", "slug": "profile-nonexistent"},
            ]
        }

    applied = await consolidate_user_stage2(uid, llm_caller=fake_mixed_ops)
    assert applied == 1
    assert not stage1_file.exists()
    assert "夜跑偏好" in read_index(uid)

    # 连续瞬时失败 3 次 -> 移入 _stage1_failed 毒丸目录并解除 _stage1 阻塞
    poison_file = safe_join(uid, "_stage1", "conv_poison.json")
    failed_file = safe_join(uid, "_stage1_failed", "conv_poison.json")
    atomic_write_json(
        poison_file,
        {
            "conversationId": "conv_poison",
            "until": 2,
            "candidates": [{"type": "profile", "title": "坏草稿", "body": "测试重试上限"}],
        },
    )

    async def broken_llm(*args):
        raise RuntimeError("upstream timeout")

    assert await consolidate_user_stage2(uid, llm_caller=broken_llm) == 0
    assert poison_file.exists() and not failed_file.exists()
    assert await consolidate_user_stage2(uid, llm_caller=broken_llm) == 0
    assert poison_file.exists() and not failed_file.exists()
    assert await consolidate_user_stage2(uid, llm_caller=broken_llm) == 0
    assert not poison_file.exists() and failed_file.exists()


async def test_stage2_provides_related_full_note_bodies_for_update():
    """P0-2：Stage 2 合并前自动检索并附带相关已有手记完整正文，避免 update 盲写丢细节。"""
    from app.workspace.sandbox import atomic_write_json, safe_join

    uid = 16
    existing = await save_note(
        uid,
        note_type="profile",
        title="居家训练习惯与场所",
        hook="客厅空间有限",
        body="客厅只有两平米铺瑜伽垫的空间，且楼下邻居对夜间跳跃噪声敏感，平时只能静音徒手练。",
    )
    stage1_file = safe_join(uid, "_stage1", "conv_merge.json")
    atomic_write_json(
        stage1_file,
        {
            "conversationId": "conv_merge",
            "until": 4,
            "candidates": [
                {"type": "profile", "title": "居家训练补充", "hook": "周末可用小区空地", "body": "周末可以去楼下空地训练"}
            ],
        },
    )

    captured_prompts: list[str] = []

    async def inspect_stage2(system_prompt: str, user_prompt: str, max_tokens: int):
        captured_prompts.append(user_prompt)
        return {
            "ops": [
                {
                    "op": "update",
                    "slug": existing.slug,
                    "type": "profile",
                    "title": "居家训练习惯与场所",
                    "hook": "工作日静音居家，周末可去空地",
                    "body": "客厅只有两平米铺瑜伽垫的空间且楼下对噪声敏感，工作日静音徒手练；周末可去楼下空地训练。",
                }
            ]
        }

    applied = await consolidate_user_stage2(uid, llm_caller=inspect_stage2)
    assert applied == 1
    assert captured_prompts
    # 验证完整正文中的细节（超过 hook 45 字截断部分）已喂给 Stage 2
    assert "楼下邻居对夜间跳跃噪声敏感" in captured_prompts[0]
    updated = await read_note(uid, existing.slug, track_usage=False)
    assert updated is not None
    assert "楼下对噪声敏感" in updated.body and "楼下空地" in updated.body


async def test_rejected_undo_note_and_fast_channel_notices_prevent_resurrection():
    """P0-3：前端撤销/遗忘写入拒绝清单，Stage 1 透传快通道注记与拒绝清单，Stage 2 代码层硬拦复活。"""
    from app.workspace.memory_store import get_recent_rejected_notes, retire_note
    from app.workspace.sandbox import safe_join

    uid = 17
    note = await save_note(
        uid,
        note_type="feedback",
        title="周中不排早课",
        hook="7点前没空",
        body="周中早上 7 点前不排训练",
        why="用户说要早起通勤",
        how_to_apply="周一到周五不安排早于 7 点的课",
    )
    # 模拟前端点「撤销」
    assert await retire_note(uid, note.slug, record_rejection=True, reason="user_undo_or_retire") is True
    rejected = get_recent_rejected_notes(uid)
    assert any(r["slug"] == note.slug for r in rejected)

    conv = await create_conversation(uid, title="作息偏好")
    await append_message(uid, conv["id"], role="user", content="记住，以后周中别排7点前的课")
    await append_message(
        uid,
        conv["id"],
        role="assistant",
        content="好的已记住",
        notices=[{"kind": "memory_saved", "slug": note.slug, "text": "已记住（feedback）：周中不排早课"}],
    )
    await append_message(uid, conv["id"], role="user", content="另外我喜欢听电子乐跑步")
    await append_message(uid, conv["id"], role="assistant", content="收到")

    stage1_prompts: list[str] = []

    async def fake_s1(system_prompt: str, user_prompt: str, max_tokens: int):
        stage1_prompts.append(user_prompt)
        return {
            "candidates": [
                {
                    "type": "feedback",
                    "title": "周中不排早课",
                    "hook": "7点前没空",
                    "body": "周中早上 7 点前不排训练",
                    "why": "早起通勤",
                    "how_to_apply": "周中不排 7 点前",
                }
            ],
            "health_signals": [],
            "session_summary": "讨论早课和听歌习惯",
        }

    res = await extract_session_stage1(uid, conv["id"], llm_caller=fake_s1)
    assert res is not None
    assert "本轮已即时处理记忆：已记住（feedback）：周中不排早课" in stage1_prompts[0]
    assert "周中不排早课" in stage1_prompts[0] and "主动撤销/删除" in stage1_prompts[0]

    # 即使 Stage 2 LLM 仍试图 add 已撤销的条目，宿主 Python 硬守门拦截复活且正常清理 _stage1
    async def hallucinating_s2(*args):
        return {
            "ops": [
                {
                    "op": "add",
                    "type": "feedback",
                    "title": "周中不排早课",
                    "hook": "7点前没空",
                    "body": "周中早上 7 点前不排训练",
                    "why": "早起通勤",
                    "how_to_apply": "周中不排 7 点前",
                }
            ]
        }

    applied = await consolidate_user_stage2(uid, llm_caller=hallucinating_s2)
    assert applied == 0
    assert list_notes(uid, include_retired=False) == []
    assert not safe_join(uid, "_stage1", f"{conv['id']}.json").exists()

    # 用户手动捞回后，应清除拒绝清单
    assert await restore_note(uid, note.slug) is True
    assert not any(r["slug"] == note.slug for r in get_recent_rejected_notes(uid))


async def test_stage2_optimistic_revision_aborts_on_concurrent_user_edit():
    """P1-5：Stage 2 调 LLM 期间若用户手动修改手记，乐观版本号检测到并发变更并放弃陈旧落盘（不计失败次数）。"""
    from app.workspace.sandbox import atomic_write_json, read_json, safe_join

    uid = 18
    existing = await save_note(uid, note_type="goal", title="减脂目标", body="目标减脂 3 斤")
    stage1_file = safe_join(uid, "_stage1", "conv_race.json")
    atomic_write_json(
        stage1_file,
        {
            "conversationId": "conv_race",
            "until": 2,
            "candidates": [{"type": "goal", "title": "减脂目标", "body": "旧候选：目标减脂 4 斤"}],
        },
    )

    async def slow_s2_with_concurrent_edit(*args):
        # 模拟 LLM 思考期间用户在前端抽屉亲手改了笔记
        await save_note(uid, note_type="goal", title="减脂目标", body="用户亲手改成的目标：减脂 6 斤", slug=existing.slug)
        return {
            "ops": [
                {
                    "op": "update",
                    "slug": existing.slug,
                    "type": "goal",
                    "title": "减脂目标",
                    "body": "后台陈旧覆盖：减脂 4 斤",
                }
            ]
        }

    applied = await consolidate_user_stage2(uid, llm_caller=slow_s2_with_concurrent_edit)
    assert applied == 0
    # 用户亲手改的内容未被后台陈旧结果覆盖
    latest = await read_note(uid, existing.slug, track_usage=False)
    assert latest is not None and "减脂 6 斤" in latest.body
    # 草稿保留供下轮基于新版本重试，且不计为 stage2Attempts 故障
    assert stage1_file.exists()
    assert read_json(stage1_file, {}).get("stage2Attempts") is None


async def test_stage2_daily_consolidate_quota(monkeypatch):
    """P0-1：Stage 2 整合也受每日配额约束。"""
    from app.config import settings
    from app.workspace.sandbox import atomic_write_json, safe_join

    uid = 19
    monkeypatch.setattr(settings, "memory_daily_max_extractions_per_user", 1)

    for idx in (1, 2):
        atomic_write_json(
            safe_join(uid, "_stage1", f"c{idx}.json"),
            {"conversationId": f"c{idx}", "until": 2, "candidates": [{"type": "profile", "title": f"偏好{idx}", "body": f"内容{idx}"}]},
        )
        async def ok_s2(*args, i=idx):
            return {"ops": [{"op": "add", "type": "profile", "title": f"偏好{i}", "body": f"内容{i}"}]}

        applied = await consolidate_user_stage2(uid, llm_caller=ok_s2)
        if idx == 1:
            assert applied == 1
        else:
            assert applied == 0
            assert safe_join(uid, "_stage1", "c2.json").exists()


async def test_health_proposals_merge_same_part_and_equipment_without_duplicates():
    """P1-4：同部位伤病或纯器械待确认提案自动合并去重，不堆叠重复卡片。"""
    from app.workspace.health_store import add_proposal

    uid = 20
    p1 = await add_proposal(
        uid,
        {
            "kind": "add",
            "part": "左膝",
            "description": "下楼隐隐作痛",
            "forbidden_actions": ["深蹲"],
            "safe_alternatives": ["游泳"],
        },
        source="stage1:c1",
    )
    p2 = await add_proposal(
        uid,
        {
            "kind": "update",
            "part": "左膝",
            "description": "跑步后膝盖发胀",
            "forbidden_actions": ["深蹲", "跳绳"],
            "safe_alternatives": ["椭圆机"],
        },
        source="stage1:c2",
    )
    assert p1["id"] == p2["id"]
    assert p2["mergeCount"] == 2

    # 不同部位独立保留
    await add_proposal(
        uid,
        {"kind": "add", "part": "右踝", "description": "轻微扭伤", "forbidden_actions": ["冲刺跑"]},
        source="stage1:c3",
    )

    # 纯器械提案合并，且新增强制抵消旧移除
    e1 = await add_proposal(uid, {"kind": "update", "equipment": ["壶铃"], "remove_equipment": ["跳绳"]}, source="stage1:c4")
    e2 = await add_proposal(uid, {"kind": "update", "equipment": ["弹力带", "跳绳"]}, source="stage1:c5")
    assert e1["id"] == e2["id"]

    pending = list_proposals(uid)
    assert len(pending) == 3
    knee = next(p for p in pending if p["payload"].get("part") == "左膝")
    assert "下楼隐隐作痛" in knee["payload"]["description"] and "跑步后膝盖发胀" in knee["payload"]["description"]
    assert knee["payload"]["forbidden_actions"] == ["深蹲", "跳绳"]
    assert knee["payload"]["safe_alternatives"] == ["游泳", "椭圆机"]
    eq_prop = next(p for p in pending if not p["payload"].get("part"))
    assert eq_prop["payload"]["equipment"] == ["壶铃", "弹力带", "跳绳"]
    assert eq_prop["payload"]["remove_equipment"] == []


async def test_run_lifecycle_pass_bounded_concurrency_and_timeout_isolation():
    """P2：后台巡检跨用户使用 Semaphore 有界并发，且单用户异常/超时熔断不阻塞其他用户。"""
    import asyncio
    from app.workspace.lifecycle import run_lifecycle_pass
    from app.workspace.sandbox import atomic_write_json, read_json, safe_join

    user_ids = [101, 102, 103, 104, 105, 106]
    old_ts = (utcnow() - timedelta(minutes=30)).isoformat().replace("+00:00", "Z")

    for uid in user_ids:
        conv = await create_conversation(uid, title=f"用户{uid}会话")
        await append_message(uid, conv["id"], role="user", content=f"我是用户{uid}，喜欢晚上训练")
        await append_message(uid, conv["id"], role="assistant", content="收到")
        await append_message(uid, conv["id"], role="user", content="周末通常练游泳")
        await append_message(uid, conv["id"], role="assistant", content="好的")
        # 回拨 lastMessageAt 使其满足闲置 ≥20 分钟门槛
        idx_path = safe_join(uid, "conversations", "index.json")
        rows = read_json(idx_path, [])
        for row in rows:
            row["lastMessageAt"] = old_ts
        atomic_write_json(idx_path, rows)

    in_flight = 0
    peak_in_flight = 0

    async def fake_llm(system_prompt: str, user_prompt: str, max_tokens: int):
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            # 102 模拟挂死触发单用户超时熔断
            if "用户102" in user_prompt:
                await asyncio.sleep(3.0)
            # 103 模拟单用户异常
            if "用户103" in user_prompt:
                raise RuntimeError("boom for 103")
            await asyncio.sleep(0.05)
            if "Stage 1" in system_prompt:
                return {
                    "candidates": [{"type": "profile", "title": "夜练偏好", "body": "喜欢晚上训练与周末游泳"}],
                    "health_signals": [],
                    "session_summary": "讨论训练时间偏好",
                }
            return {
                "ops": [{"op": "add", "type": "profile", "title": "夜练偏好", "body": "喜欢晚上训练与周末游泳"}]
            }
        finally:
            in_flight -= 1

    stats = await run_lifecycle_pass(
        max_concurrency=2,
        user_timeout=1.2,
        llm_caller=fake_llm,
        now=utcnow() + timedelta(minutes=30),
    )
    assert peak_in_flight == 2
    assert stats["scannedUsers"] == 6
    # 6 个用户中 102 超时、103 报错，其余 4 个正常完成 Stage 1 + Stage 2
    assert stats["extracted"] == 4
    assert stats["consolidated"] == 4
    for ok_uid in (101, 104, 105, 106):
        assert "夜练偏好" in read_index(ok_uid)
    # 失败用户不污染自身数据也不影响他人，且留在脏集等待下次重试；成功用户自动移出脏集
    assert list_notes(102) == []
    assert list_notes(103) == []
    from app.workspace.lifecycle import get_dirty_users

    remaining_dirty = get_dirty_users()
    assert 102 in remaining_dirty and 103 in remaining_dirty
    for ok_uid in (101, 104, 105, 106):
        assert ok_uid not in remaining_dirty


async def test_lifecycle_dirty_queue_skips_silent_users_and_daily_stale_sweep():
    """增量脏集巡检只扫活跃到点用户（O(活跃用户数)），沉默用户留给每日低峰分批冷扫。"""
    from app.workspace.lifecycle import (
        get_dirty_users,
        mark_user_dirty,
        run_daily_stale_sweep,
        run_lifecycle_pass,
    )
    from app.workspace.sandbox import atomic_write_json, read_json, safe_join

    # 1. 创建 10 个沉默用户，每人都有 1 条已过期笔记（不应在高频 5 分钟巡检被扫盘）
    for silent_uid in range(201, 211):
        await save_note(
            silent_uid,
            note_type="episode",
            title="去年出差",
            body="酒店无器械",
            expires="2020-01-01",
        )

    # 2. 创建 2 个活跃用户：301 尚在 20 分钟冷却期内，302 已满闲置门槛
    for uid in (301, 302):
        conv = await create_conversation(uid, title=f"用户{uid}")
        await append_message(uid, conv["id"], role="user", content=f"用户{uid}平时喜欢夜跑")
        await append_message(uid, conv["id"], role="assistant", content="好的")
        await append_message(uid, conv["id"], role="user", content="周末喜欢游泳")
        await append_message(uid, conv["id"], role="assistant", content="收到")

    now = utcnow()
    old_ts = (now - timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
    idx_302 = safe_join(302, "conversations", "index.json")
    rows_302 = read_json(idx_302, [])
    for row in rows_302:
        row["lastMessageAt"] = old_ts
    atomic_write_json(idx_302, rows_302)
    mark_user_dirty(302, ready_at=0.0)

    called_prompts: list[str] = []

    async def fake_llm(system_prompt: str, user_prompt: str, max_tokens: int):
        called_prompts.append(user_prompt)
        if "Stage 1" in system_prompt:
            return {
                "candidates": [{"type": "profile", "title": "夜跑偏好", "body": "喜欢夜跑和周末游泳"}],
                "health_signals": [],
                "session_summary": "记录运动时间偏好",
            }
        return {
            "ops": [{"op": "add", "type": "profile", "title": "夜跑偏好", "body": "喜欢夜跑和周末游泳"}]
        }

    # 第一轮高频巡检：仅 302 到点被处理；301 在冷却期不扫，201..210 沉默用户完全不扫
    stats1 = await run_lifecycle_pass(llm_caller=fake_llm, now=now)
    assert stats1["scannedUsers"] == 1
    assert stats1["extracted"] == 1
    assert stats1["consolidated"] == 1
    assert "夜跑偏好" in read_index(302)
    assert 302 not in get_dirty_users()
    assert 301 in get_dirty_users()
    # 沉默用户的过期笔记尚未在高频巡检中被触碰
    assert len(list_notes(201)) == 1

    # 30 分钟后第二轮巡检：301 到点被处理并自动移出脏集
    stats2 = await run_lifecycle_pass(llm_caller=fake_llm, now=now + timedelta(minutes=30))
    assert stats2["scannedUsers"] == 1
    assert stats2["extracted"] == 1
    assert stats2["consolidated"] == 1
    assert "夜跑偏好" in read_index(301)
    assert get_dirty_users() == {}

    # 每日低峰分批冷扫：将 10 个沉默用户的过期笔记全部优雅淡出
    sweep = await run_daily_stale_sweep(batch_size=4, pause_seconds=0.0, now=now)
    assert sweep["retired"] == 10
    for silent_uid in range(201, 211):
        assert list_notes(silent_uid) == []
