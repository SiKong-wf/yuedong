"""测试工具结果外置存储与三层安全保障（源头白名单裁剪 + 确定性 Pre-Read Hook + 跟随上下文同步清理）。"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from app.auth import UserIdentity
from app.config import settings
from app.db.engine import session_scope
from app.db.models import CoachToolResult
from app.engine.context_builder import build_messages
from app.engine.orchestrator import run_coach_chat
from app.tools.registry import dispatch_tool
from app.tools.tool_store import set_tool_enabled
from app.workspace.conv_store import (
    append_message,
    create_conversation,
    delete_conversation,
    get_conversation,
    set_incognito,
    update_compaction,
)
from app.workspace.memory_store import save_note
from app.workspace.tool_result_store import (
    get_tool_result_by_ref,
    list_tool_result_refs_for_seqs,
    save_turn_tool_results,
)
from conftest import FakeGatewayClient, make_stream_chunks


async def _count_tool_results(user_id: int, conv_id: str) -> int:
    async with session_scope() as session:
        val = (
            await session.execute(
                select(func.count(CoachToolResult.id)).where(
                    CoachToolResult.user_id == user_id,
                    CoachToolResult.conv_id == conv_id,
                )
            )
        ).scalar_one()
        return int(val or 0)


async def test_layer3_whitelist_and_skeleton_stripping(user_identity: UserIdentity):
    """第 3 层防御：强实时工具与写工具 0 入库；半静态工具剔除所有易变数值仅存 ID 骨架；拒答知识不入库。"""
    uid = user_identity.user_id
    conv = await create_conversation(uid, title="白名单测试")
    cid = conv["id"]
    await append_message(uid, cid, role="user", content="查一堆东西")
    amsg = await append_message(uid, cid, role="assistant", content="查完了")

    full_steps = [
        # 黑名单/默认拒绝：强实时工具 & 写工具 & read_tool_result 自身 -> 绝不入库
        {"tool": "calc_best_deal", "arguments": {"product_id": 101}, "result": json.dumps({"productId": 101, "bestOption": {"payFen": 8500}})},
        {"tool": "get_leaderboard_gap", "arguments": {}, "result": json.dumps({"myRank": 5, "myPoints": 200})},
        {"tool": "admin_audit_overview", "arguments": {}, "result": json.dumps({"lowStockProducts": []})},
        {"tool": "check_in_today", "arguments": {}, "result": json.dumps({"signed": True})},
        {"tool": "save_note", "arguments": {}, "result": json.dumps({"saved": True})},
        {"tool": "read_tool_result", "arguments": {"ref_id": "tr_111111111111"}, "result": json.dumps({"refId": "tr_111111111111"})},
        # 知识库拒答 -> 不入库
        {"tool": "search_knowledge", "arguments": {"query": "胰岛素剂量"}, "result": json.dumps({"shouldRefuse": True, "chunks": [{"content": "x"}]})},
        # 允许 full：正常知识库命中
        {"tool": "search_knowledge", "arguments": {"query": "积分上限"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"citation": "[sport-rules.md § 积分]", "content": "每日上限100分"}]})},
        # 允许 skeleton：商城搜索 -> 必须剔除价格/库存/销量/秒杀库存
        {
            "tool": "search_gear_and_deals",
            "arguments": {"keyword": "跑鞋"},
            "result": json.dumps({
                "products": [
                    {
                        "productId": 101,
                        "name": "飞影跑鞋",
                        "categoryName": "跑鞋",
                        "priceFen": 39900,
                        "priceYuan": "¥399.00",
                        "stock": 9,
                        "sold": 88,
                        "seckill": {"seckillId": 77, "seckillPriceFen": 29900, "availableStock": 3, "myBought": 0},
                    }
                ]
            }),
        },
        # 允许 skeleton：全景快照 -> 必须剔除 todayPoints / sign / rank / planProgress
        {
            "tool": "get_coach_snapshot",
            "arguments": {"days": 7},
            "result": json.dumps({
                "mySports": [{"id": 3, "name": "慢跑", "icon": "🏃"}],
                "recentRecords": [{"id": 88, "sportName": "慢跑", "userSportId": 3, "durationSec": 1800, "minutes": 30.0, "submitTime": "2026-12-28 10:00:00"}],
                "todayPoints": {"total": 31, "sportPoints": 30, "sportRemainingCap": 70},
                "sign": {"signedToday": True, "continuousDays": 5},
                "rank": {"myRank": 12, "myPoints": 300},
                "planProgress": {"completionRate": 50},
            }),
        },
        # 允许 skeleton：订单与优惠券 -> 必须剔除 status / payYuan / termEndTime
        {
            "tool": "get_my_orders_and_coupons",
            "arguments": {},
            "result": json.dumps({
                "orders": [{"orderId": 501, "orderNo": "YD501", "status": 0, "payYuan": "¥99.00", "createTime": "2026-12-28 09:00:00", "items": [{"productName": "护膝"}]}],
                "unusedCoupons": [{"userCouponId": 901, "name": "减20券", "discountType": 1, "discountValue": 2000, "termEndTime": "2026-12-31"}],
            }),
        },
    ]

    refs = await save_turn_tool_results(
        uid,
        cid,
        message_id=amsg["dbId"],
        message_seq=amsg["seq"],
        incognito=False,
        full_steps=full_steps,
    )
    saved_tools = [r["tool"] for r in refs]
    assert saved_tools == ["search_knowledge", "search_gear_and_deals", "get_coach_snapshot", "get_my_orders_and_coupons"]
    assert await _count_tool_results(uid, cid) == 4

    # 逐条核验骨架脱敏
    by_tool = {r["tool"]: await get_tool_result_by_ref(uid, cid, r["refId"]) for r in refs}

    shop_data = by_tool["search_gear_and_deals"]["data"]
    assert shop_data["products"][0] == {"index": 1, "productId": 101, "name": "飞影跑鞋", "categoryName": "跑鞋", "seckillId": 77}
    assert "stock" not in json.dumps(shop_data)
    assert "price" not in json.dumps(shop_data).lower()

    snap_data = by_tool["get_coach_snapshot"]["data"]
    assert set(snap_data.keys()) == {"mySports", "recentRecords"}
    assert snap_data["recentRecords"][0]["recordId"] == 88
    assert "todayPoints" not in json.dumps(snap_data)
    assert "myRank" not in json.dumps(snap_data)

    order_data = by_tool["get_my_orders_and_coupons"]["data"]
    assert order_data["orders"][0]["orderId"] == 501
    assert order_data["orders"][0]["itemNames"] == ["护膝"]
    assert "payYuan" not in json.dumps(order_data)
    assert "status" not in json.dumps(order_data)
    assert order_data["unusedCoupons"][0] == {"index": 1, "userCouponId": 901, "name": "减20券"}


async def test_layer2_pre_read_hook_guards(user_identity: UserIdentity):
    """第 2 层防御：格式/越权/白名单脏行/停用工具/已压缩/无痕隔离/手记版本变更全部被确定性 Hook 拦下。"""
    uid = user_identity.user_id
    other_identity = UserIdentity(user_id=uid + 99, token="tok", username="other", role="USER")

    conv1 = await create_conversation(uid, title="会话1")
    conv2 = await create_conversation(uid, title="会话2")
    await append_message(uid, conv1["id"], role="user", content="u1")
    m1 = await append_message(uid, conv1["id"], role="assistant", content="a1")

    note = await save_note(uid, note_type="profile", title="夜跑偏好", body="晚上八点后跑步")
    refs = await save_turn_tool_results(
        uid,
        conv1["id"],
        message_id=m1["dbId"],
        message_seq=m1["seq"],
        incognito=False,
        full_steps=[
            {"tool": "search_knowledge", "arguments": {"query": "规则"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"content": "满10分钟1分"}]})},
            {"tool": "read_note", "arguments": {"slug": note.slug}, "result": json.dumps({"found": True, "note": note.to_dict()})},
        ],
    )
    know_ref = refs[0]["refId"]
    note_ref = refs[1]["refId"]

    # 1. 合法读取放行
    ok_res = await dispatch_tool("read_tool_result", {"ref_id": know_ref}, user_identity, conv_id=conv1["id"])
    assert ok_res.status == "ok"
    assert "满10分钟1分" in ok_res.output_json

    # 2. 非法句柄格式拦截
    bad_fmt = await dispatch_tool("read_tool_result", {"ref_id": "12345"}, user_identity, conv_id=conv1["id"])
    assert bad_fmt.status == "blocked"
    assert bad_fmt.hook["rule"] == "tool_result_invalid_ref"

    # 3. 跨用户 / 跨会话越权拦截
    cross_user = await dispatch_tool("read_tool_result", {"ref_id": know_ref}, other_identity, conv_id=conv1["id"])
    assert cross_user.status == "blocked"
    assert cross_user.hook["rule"] == "tool_result_not_found"

    cross_conv = await dispatch_tool("read_tool_result", {"ref_id": know_ref}, user_identity, conv_id=conv2["id"])
    assert cross_conv.status == "blocked"
    assert cross_conv.hook["rule"] == "tool_result_not_found"

    # 4. 已压缩消息（message_seq <= compact_until_seq）拦截
    compacted_res = await dispatch_tool(
        "read_tool_result",
        {"ref_id": know_ref},
        user_identity,
        conv_id=conv1["id"],
        compact_until_seq=m1["seq"],
    )
    assert compacted_res.status == "blocked"
    assert compacted_res.hook["rule"] == "tool_result_compacted"

    # 5. 无痕模式不可读取普通模式存档
    incog_res = await dispatch_tool(
        "read_tool_result",
        {"ref_id": know_ref},
        user_identity,
        incognito=True,
        conv_id=conv1["id"],
    )
    assert incog_res.status == "blocked"
    assert incog_res.hook["rule"] == "tool_result_incognito_guard"

    # 6. 手记修改后 notes_revision 变化 -> 旧手记存档实时作废
    ok_note = await dispatch_tool("read_tool_result", {"ref_id": note_ref}, user_identity, conv_id=conv1["id"])
    assert ok_note.status == "ok"
    await save_note(uid, note_type="profile", title="夜跑偏好", body="改为早上七点跑步", slug=note.slug)
    stale_note = await dispatch_tool("read_tool_result", {"ref_id": note_ref}, user_identity, conv_id=conv1["id"])
    assert stale_note.status == "blocked"
    assert stale_note.hook["rule"] == "tool_result_stale_notes"

    # 7. 手工注入一条黑名单脏行（calc_best_deal）-> Hook 仍按白名单硬拦
    dirty_ref = "tr_deadbeef1234"
    async with session_scope() as session:
        await session.execute(
            mysql_insert(CoachToolResult).values(
                ref_id=dirty_ref,
                user_id=uid,
                conv_id=conv1["id"],
                message_id=m1["dbId"],
                message_seq=m1["seq"],
                step_idx=9,
                tool_name="calc_best_deal",
                recall_mode="full",
                incognito=0,
                summary="脏行",
                payload_json='{"payFen":1}',
                created_at=func.utc_timestamp(3),
            )
        )
    dirty_res = await dispatch_tool("read_tool_result", {"ref_id": dirty_ref}, user_identity, conv_id=conv1["id"])
    assert dirty_res.status == "blocked"
    assert dirty_res.hook["rule"] == "tool_result_policy_guard"

    # 8. 工具在注册表中被热停用 -> 禁止回查
    await set_tool_enabled("search_knowledge", False)
    disabled_res = await dispatch_tool("read_tool_result", {"ref_id": know_ref}, user_identity, conv_id=conv1["id"])
    assert disabled_res.status == "blocked"
    assert disabled_res.hook["rule"] == "tool_result_permission_guard"


async def test_lifecycle_sync_cleanup_on_compact_incognito_and_delete(user_identity: UserIdentity):
    """验证三条清理路径：/compact 同步删旧、切换无痕即清旧无痕、删会话级联全清（无时间过期）。"""
    uid = user_identity.user_id
    conv = await create_conversation(uid, title="同步清理测试")
    cid = conv["id"]

    await append_message(uid, cid, role="user", content="u1")
    a1 = await append_message(uid, cid, role="assistant", content="a1")
    r1 = await save_turn_tool_results(
        uid, cid, message_id=a1["dbId"], message_seq=a1["seq"], incognito=False,
        full_steps=[{"tool": "search_knowledge", "arguments": {"query": "q1"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"content": "c1"}]})}],
    )

    await append_message(uid, cid, role="user", content="u2")
    a2 = await append_message(uid, cid, role="assistant", content="a2")
    r2 = await save_turn_tool_results(
        uid, cid, message_id=a2["dbId"], message_seq=a2["seq"], incognito=False,
        full_steps=[{"tool": "search_knowledge", "arguments": {"query": "q2"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"content": "c2"}]})}],
    )

    # 1. /compact 折叠至 a1.seq -> 同步物理删 r1，保留 r2
    await update_compaction(uid, cid, "前两轮摘要", until_seq=a1["seq"])
    assert await get_tool_result_by_ref(uid, cid, r1[0]["refId"]) is None
    assert await get_tool_result_by_ref(uid, cid, r2[0]["refId"]) is not None

    # 2. 切入无痕模式发消息并存无痕工具结果 -> 切回普通模式瞬间清掉无痕存档，普通 r2 完好保留
    await set_incognito(uid, cid, True)
    await append_message(uid, cid, role="user", content="无痕问")
    a_inc = await append_message(uid, cid, role="assistant", content="无痕答")
    r_inc = await save_turn_tool_results(
        uid, cid, message_id=a_inc["dbId"], message_seq=a_inc["seq"], incognito=True,
        full_steps=[{"tool": "search_knowledge", "arguments": {"query": "inc"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"content": "inc"}]})}],
    )
    assert await get_tool_result_by_ref(uid, cid, r_inc[0]["refId"]) is not None

    await set_incognito(uid, cid, False)
    assert await get_tool_result_by_ref(uid, cid, r_inc[0]["refId"]) is None
    assert await get_tool_result_by_ref(uid, cid, r2[0]["refId"]) is not None

    # 3. 删会话 -> 级联全清
    assert await delete_conversation(uid, cid) is True
    assert await _count_tool_results(uid, cid) == 0


async def test_context_window_alignment_and_kv_cache_prefix_stability(user_identity: UserIdentity):
    """验证被字符预算裁剪掉的旧消息不出现在队尾句柄中，且 L1~L3 消息字节级不变（护住 Prefix KV Cache）。"""
    uid = user_identity.user_id
    conv = await create_conversation(uid, title="窗口对齐测试")
    cid = conv["id"]

    await append_message(uid, cid, role="user", content="第一轮：" + "旧" * 600)
    a1 = await append_message(uid, cid, role="assistant", content="第一轮回复：" + "答" * 600)
    await append_message(uid, cid, role="user", content="第二轮：" + "新" * 200)
    a2 = await append_message(uid, cid, role="assistant", content="第二轮回复：" + "复" * 200)

    conv_latest = await get_conversation(uid, cid)
    assert conv_latest is not None

    # 先在没有工具存档时构建一次，记录 L1~L3 前缀
    msgs_before = await build_messages(uid, conv_latest, "第三轮提问")
    prefix_before = msgs_before[:-1]

    # 写入 a1 与 a2 两条工具存档
    r1 = await save_turn_tool_results(
        uid, cid, message_id=a1["dbId"], message_seq=a1["seq"], incognito=False,
        full_steps=[{"tool": "search_knowledge", "arguments": {"query": "旧规则"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"content": "旧"}]})}],
    )
    r2 = await save_turn_tool_results(
        uid, cid, message_id=a2["dbId"], message_seq=a2["seq"], incognito=False,
        full_steps=[{"tool": "search_knowledge", "arguments": {"query": "新规则"}, "result": json.dumps({"shouldRefuse": False, "chunks": [{"content": "新"}]})}],
    )

    msgs_after = await build_messages(uid, conv_latest, "第三轮提问")
    # L1~L3 前缀字节级完全不变，仅 L4 队尾包含两个句柄
    assert msgs_after[:-1] == prefix_before
    assert r1[0]["refId"] in msgs_after[-1]["content"]
    assert r2[0]["refId"] in msgs_after[-1]["content"]

    # 调小预算把第一轮挤出窗口 -> 队尾自动隐藏被裁剪的 r1，仅保留仍在窗口内的 r2
    orig_budget = settings.chat_max_context_chars
    try:
        fixed_len = sum(len(m["content"]) for m in msgs_before[:2])
        settings.chat_max_context_chars = fixed_len + 600
        msgs_trimmed = await build_messages(uid, conv_latest, "第三轮提问")
        tail = msgs_trimmed[-1]["content"]
        assert r1[0]["refId"] not in tail
        assert r2[0]["refId"] in tail
    finally:
        settings.chat_max_context_chars = orig_budget


async def test_e2e_delete_sport_record_via_recalled_snapshot_skeleton(user_identity: UserIdentity):
    """端到端非商城业务闭环：Turn1 查全景快照仅存打卡 ID 骨架；Turn2 回查骨架拿到 recordId 后签发删除确认卡。"""
    gw = FakeGatewayClient({
        ("GET", "/api/sport/my-types"): [{"id": 3, "name": "慢跑", "icon": "🏃"}],
        ("GET", "/api/sport/records/page"): {
            "list": [{"id": 88, "userSportId": 3, "sportName": "慢跑", "duration": 1800, "submitTime": "2026-12-28 08:00:00"}]
        },
        ("GET", "/api/points/today"): {"totalPoints": 31, "items": [{"type": 1, "points": 30, "maxPoints": 100}]},
        ("GET", "/api/sign-records"): {"month": "2026-12", "signedDays": [28], "continuousDays": 5},
        ("GET", "/api/boards/total/my-rank"): {"seasonId": 1, "seasonName": "12月赛季", "myRank": 10, "myPoints": 200},
    })

    recalled_payloads: list[dict] = []

    class FakeDeleteFlowLLM:
        def __init__(self) -> None:
            self.step = 0

        async def _create(self, **kwargs):
            self.step += 1
            msgs = list(kwargs.get("messages") or [])
            if self.step == 1:
                return make_stream_chunks(tool_calls=[{"name": "get_coach_snapshot", "arguments": '{"days":7}'}])
            if self.step == 2:
                return make_stream_chunks(text="你今天慢跑了 30 分钟，今日总积分 31 分。")
            if self.step == 3:
                tail = msgs[-1]["content"]
                m = re.search(r"(tr_[a-f0-9]{12})\(get_coach_snapshot", tail)
                assert m is not None, f"Turn2 队尾缺少 get_coach_snapshot 骨架句柄：{tail}"
                return make_stream_chunks(
                    tool_calls=[{"name": "read_tool_result", "arguments": json.dumps({"ref_id": m.group(1)})}]
                )
            if self.step == 4:
                tool_msg = msgs[-1]
                assert tool_msg["role"] == "tool"
                recalled = json.loads(tool_msg["content"])
                recalled_payloads.append(recalled)
                rid = recalled["data"]["recentRecords"][0]["recordId"]
                return make_stream_chunks(
                    tool_calls=[{
                        "name": "propose_sport_record",
                        "arguments": json.dumps({"action": "delete", "record_id": rid, "record_label": "删除今天慢跑 30 分钟记录"}),
                    }]
                )
            return make_stream_chunks(text="已为你生成删除慢跑记录的确认卡，请核对后点击确认。")

        @property
        def chat(self):
            return SimpleNamespace(completions=SimpleNamespace(create=self._create))

    llm = FakeDeleteFlowLLM()
    r1 = await run_coach_chat(user_identity, "看看我今天运动情况", llm_client=llm, gw=gw)
    r2 = await run_coach_chat(user_identity, "帮我把今天那条慢跑记录删了", conversation_id=r1["conversation_id"], llm_client=llm, gw=gw)

    assert len(recalled_payloads) == 1
    assert recalled_payloads[0]["recallMode"] == "skeleton"
    assert "todayPoints" not in recalled_payloads[0]["data"]
    assert "rank" not in recalled_payloads[0]["data"]
    assert len(r2["action_cards"]) == 1
    assert r2["action_cards"][0]["actionType"] == "sport_record_delete"
    assert r2["action_cards"][0]["details"][0]["value"] == "88"
