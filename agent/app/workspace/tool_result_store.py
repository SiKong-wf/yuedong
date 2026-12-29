"""工具结果外置存储与白名单骨架裁剪（第 3 层防御：源头控制）。

设计原则：
1. 严格白名单（Default-Deny）：只有列入 TOOL_RECALL_POLICY 的工具才写入 `coach_tool_result`，
   强实时工具（calc_best_deal / get_leaderboard_gap / admin_audit_overview）与全部写工具绝不入库、绝不暴露句柄；
2. 静态工具（full）保留完整安全 JSON（手记类额外绑定 notes_revision 供 Hook 实时防脏读）；
3. 半静态工具（skeleton）入库前强制剔除价格、库存、积分、排名、签到与支付状态，仅留稳定 ID 与名称骨架；
4. 与上下文未压缩消息同生共死（无 expires_at）：由 conv_store 在 /compact、切无痕与删会话时同步物理删除。
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from ..config import settings
from ..db.engine import fmt_utc_iso, session_scope
from ..db.models import CoachToolResult
from .memory_store import get_notes_revision
from .sandbox import validate_conv_id, validate_user_id

REF_ID_PATTERN = re.compile(r"^tr_[a-f0-9]{10,16}$")

# 严格白名单：未列出的工具一律视为 deny（绝不写入 coach_tool_result）
TOOL_RECALL_POLICY: dict[str, str] = {
    # 第一档：静态 / 准静态全量可回查
    "search_knowledge": "full",
    "get_tool_doc": "full",
    "read_note": "full",
    "search_notes": "full",
    # 第二档：半静态仅存骨架（落库前剔除易变数值）
    "search_gear_and_deals": "skeleton",
    "get_coach_snapshot": "skeleton",
    "get_my_orders_and_coupons": "skeleton",
}

NOTE_RECALL_TOOLS = frozenset({"read_note", "search_notes"})


def _new_ref_id() -> str:
    return f"tr_{uuid.uuid4().hex[:12]}"


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_json_dict(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def extract_recall_record(
    tool_name: str,
    arguments: dict[str, Any] | None,
    raw_output_json: str,
) -> tuple[str, str, dict[str, Any]] | None:
    """按白名单策略过滤并裁剪工具返回；返回 (recall_mode, summary, safe_payload) 或 None（拒绝落库）。"""
    clean_tool = (tool_name or "").strip()
    mode = TOOL_RECALL_POLICY.get(clean_tool)
    if mode is None:
        return None

    parsed = _parse_json_dict(raw_output_json)
    if not parsed or parsed.get("blocked") is True:
        return None
    if isinstance(parsed.get("error"), str) and len(parsed) <= 2:
        return None

    args = arguments if isinstance(arguments, dict) else {}

    # ---------- 第一档：full（静态 / 准静态） ----------
    if clean_tool == "search_knowledge":
        if parsed.get("shouldRefuse") is True:
            return None
        chunks = parsed.get("chunks")
        if not isinstance(chunks, list) or not chunks:
            return None
        query = str(args.get("query") or "").strip()[:32]
        summary = f"知识库({query}): {len(chunks)}条切片" if query else f"知识库检索: {len(chunks)}条切片"
        return "full", summary[:160], parsed

    if clean_tool == "get_tool_doc":
        docs = parsed.get("docs")
        if not isinstance(docs, list) or not docs:
            return None
        names = [str(d.get("name") or "").strip() for d in docs if isinstance(d, dict) and d.get("name")]
        summary = f"工具参数说明书({', '.join(names[:4])})" if names else f"工具参数说明书({len(docs)}个)"
        return "full", summary[:160], parsed

    if clean_tool == "read_note":
        if not parsed.get("found") or not isinstance(parsed.get("note"), dict):
            return None
        note = parsed["note"]
        slug = str(note.get("slug") or args.get("slug") or "").strip()
        title = str(note.get("title") or slug).strip()[:32]
        summary = f"手记正文[{slug}]: {title}"
        return "full", summary[:160], parsed

    if clean_tool == "search_notes":
        notes = parsed.get("notes")
        if not isinstance(notes, list) or not notes:
            return None
        query = str(args.get("query") or "").strip()[:32]
        summary = f"手记搜索({query}): {len(notes)}条" if query else f"手记搜索: {len(notes)}条"
        return "full", summary[:160], parsed

    # ---------- 第二档：skeleton（半静态，强制剔除易变数值） ----------
    if clean_tool == "search_gear_and_deals":
        products = parsed.get("products")
        if not isinstance(products, list) or not products:
            return None
        skeleton_products: list[dict[str, Any]] = []
        for p in products[:10]:
            if not isinstance(p, dict):
                continue
            pid = _safe_int(p.get("productId"))
            if pid is None or pid <= 0:
                continue
            sk = p.get("seckill") if isinstance(p.get("seckill"), dict) else None
            sk_id = _safe_int(sk.get("seckillId")) if sk else None
            item: dict[str, Any] = {
                "index": len(skeleton_products) + 1,
                "productId": pid,
                "name": str(p.get("name") or "").strip()[:80],
                "categoryName": str(p.get("categoryName") or "").strip()[:40],
            }
            if sk_id is not None and sk_id > 0:
                item["seckillId"] = sk_id
            skeleton_products.append(item)
        if not skeleton_products:
            return None
        kw = str(args.get("keyword") or "").strip()[:24]
        summary = f"商城商品ID骨架({kw}): {len(skeleton_products)}件" if kw else f"商城商品ID骨架: {len(skeleton_products)}件"
        return "skeleton", summary[:160], {"products": skeleton_products}

    if clean_tool == "get_coach_snapshot":
        raw_sports = parsed.get("mySports") if isinstance(parsed.get("mySports"), list) else []
        raw_records = parsed.get("recentRecords") if isinstance(parsed.get("recentRecords"), list) else []
        my_sports: list[dict[str, Any]] = []
        for s in raw_sports[:30]:
            if not isinstance(s, dict):
                continue
            sid = _safe_int(s.get("id"))
            name = str(s.get("name") or "").strip()[:40]
            if sid is not None and sid > 0 and name:
                my_sports.append({
                    "id": sid,
                    "name": name,
                    "icon": str(s.get("icon") or "").strip()[:16],
                })
        recent_records: list[dict[str, Any]] = []
        for r in raw_records[:20]:
            if not isinstance(r, dict):
                continue
            rid = _safe_int(r.get("id"))
            if rid is None or rid <= 0:
                continue
            recent_records.append({
                "index": len(recent_records) + 1,
                "recordId": rid,
                "sportName": str(r.get("sportName") or "").strip()[:40],
                "userSportId": _safe_int(r.get("userSportId")),
                "submitTime": str(r.get("submitTime") or "").strip()[:32],
            })
        if not my_sports and not recent_records:
            return None
        summary = f"运动项目({len(my_sports)}项)与打卡记录ID骨架({len(recent_records)}条)"
        return "skeleton", summary[:160], {"mySports": my_sports, "recentRecords": recent_records}

    if clean_tool == "get_my_orders_and_coupons":
        raw_orders = parsed.get("orders") if isinstance(parsed.get("orders"), list) else []
        raw_coupons = parsed.get("unusedCoupons") if isinstance(parsed.get("unusedCoupons"), list) else []
        orders: list[dict[str, Any]] = []
        for o in raw_orders[:10]:
            if not isinstance(o, dict):
                continue
            oid = _safe_int(o.get("orderId"))
            if oid is None or oid <= 0:
                continue
            raw_items = o.get("items") if isinstance(o.get("items"), list) else []
            item_names = [
                str(it.get("productName") or it.get("name") or "").strip()[:60]
                for it in raw_items[:5]
                if isinstance(it, dict) and (it.get("productName") or it.get("name"))
            ]
            orders.append({
                "index": len(orders) + 1,
                "orderId": oid,
                "orderNo": str(o.get("orderNo") or "").strip()[:48],
                "createTime": str(o.get("createTime") or "").strip()[:32],
                "itemNames": item_names,
            })
        coupons: list[dict[str, Any]] = []
        for c in raw_coupons[:20]:
            if not isinstance(c, dict):
                continue
            cid = _safe_int(c.get("userCouponId"))
            if cid is None or cid <= 0:
                continue
            coupons.append({
                "index": len(coupons) + 1,
                "userCouponId": cid,
                "name": str(c.get("name") or "").strip()[:60],
            })
        if not orders and not coupons:
            return None
        summary = f"订单ID({len(orders)}笔)与优惠券ID骨架({len(coupons)}张)"
        return "skeleton", summary[:160], {"orders": orders, "unusedCoupons": coupons}

    return None


async def save_turn_tool_results(
    user_id: int,
    conv_id: str,
    *,
    message_id: int,
    message_seq: int,
    incognito: bool,
    full_steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """过滤并持久化本轮白名单工具结果，返回成功写入的轻量引用列表。"""
    if not settings.tool_recall_enabled or not full_steps:
        return []
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    max_chars = max(500, int(settings.tool_recall_max_payload_chars))

    prepared: list[dict[str, Any]] = []
    need_notes_rev = False
    for step_idx, step in enumerate(full_steps):
        if not isinstance(step, dict):
            continue
        tool_name = str(step.get("tool") or "").strip()
        if not tool_name:
            continue
        extracted = extract_recall_record(
            tool_name,
            step.get("arguments") if isinstance(step.get("arguments"), dict) else None,
            str(step.get("result") or ""),
        )
        if extracted is None:
            continue
        recall_mode, summary, safe_payload = extracted
        payload_text = json.dumps(safe_payload, ensure_ascii=False, default=str)[:max_chars]
        if tool_name in NOTE_RECALL_TOOLS:
            need_notes_rev = True
        prepared.append({
            "ref_id": _new_ref_id(),
            "step_idx": step_idx,
            "tool_name": tool_name,
            "recall_mode": recall_mode,
            "summary": summary,
            "payload_json": payload_text,
        })

    if not prepared:
        return []

    notes_rev: int | None = None
    if need_notes_rev and not incognito:
        notes_rev = await get_notes_revision(uid)

    incog_flag = 1 if incognito else 0
    saved_refs: list[dict[str, Any]] = []
    async with session_scope() as session:
        for item in prepared:
            row_notes_rev = notes_rev if item["tool_name"] in NOTE_RECALL_TOOLS else None
            await session.execute(
                mysql_insert(CoachToolResult).values(
                    ref_id=item["ref_id"],
                    user_id=uid,
                    conv_id=cid,
                    message_id=int(message_id),
                    message_seq=int(message_seq),
                    step_idx=int(item["step_idx"]),
                    tool_name=item["tool_name"],
                    recall_mode=item["recall_mode"],
                    incognito=incog_flag,
                    notes_revision=row_notes_rev,
                    summary=item["summary"],
                    payload_json=item["payload_json"],
                    created_at=func.utc_timestamp(3),
                )
            )
            saved_refs.append({
                "refId": item["ref_id"],
                "tool": item["tool_name"],
                "recallMode": item["recall_mode"],
                "messageSeq": int(message_seq),
                "summary": item["summary"],
            })
    return saved_refs


async def list_tool_result_refs_for_seqs(
    user_id: int,
    conv_id: str,
    *,
    incognito: bool,
    visible_seqs: list[int],
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """按当前实际留在上下文里的消息 seq 集合，拉取轻量句柄元数据（绝不读 payload_json 大列）。"""
    if not settings.tool_recall_enabled or not visible_seqs:
        return []
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    clean_seqs = sorted({int(s) for s in visible_seqs if int(s) > 0})
    if not clean_seqs:
        return []
    max_items = max(1, int(limit or settings.tool_recall_max_index_items))
    incog_flag = 1 if incognito else 0

    async with session_scope() as session:
        rows = (
            await session.execute(
                select(
                    CoachToolResult.ref_id,
                    CoachToolResult.message_seq,
                    CoachToolResult.step_idx,
                    CoachToolResult.tool_name,
                    CoachToolResult.recall_mode,
                    CoachToolResult.summary,
                    CoachToolResult.created_at,
                )
                .where(
                    CoachToolResult.user_id == uid,
                    CoachToolResult.conv_id == cid,
                    CoachToolResult.incognito == incog_flag,
                    CoachToolResult.message_seq.in_(clean_seqs),
                )
                .order_by(CoachToolResult.message_seq.desc(), CoachToolResult.step_idx.desc())
                .limit(max_items)
            )
        ).all()

    refs = [
        {
            "refId": str(r.ref_id),
            "messageSeq": int(r.message_seq),
            "stepIdx": int(r.step_idx),
            "tool": str(r.tool_name),
            "recallMode": str(r.recall_mode),
            "summary": str(r.summary or ""),
            "createdAt": fmt_utc_iso(r.created_at),
        }
        for r in rows
    ]
    return refs[::-1]


def build_tool_recall_tail_hint(refs: list[dict[str, Any]]) -> str:
    """将可回查句柄列表渲染为极简 L4 队尾提示（保护 L1~L3 Prefix KV Cache）。"""
    if not refs:
        return ""
    parts: list[str] = []
    for item in refs:
        rid = item.get("refId")
        tool = item.get("tool")
        summary = item.get("summary") or tool
        seq = item.get("messageSeq")
        if rid and tool:
            parts.append(f"{rid}({tool}·{summary}, seq={seq})")
    if not parts:
        return ""
    return (
        "[可回查历史工具存档（仅在需要静态原文或历史 ID 骨架时调用 read_tool_result；"
        "严禁用于回答实时积分/排名/库存/价格/订单状态）："
        + "；".join(parts)
        + "]"
    )


async def get_tool_result_by_ref(
    user_id: int,
    conv_id: str,
    ref_id: str,
) -> dict[str, Any] | None:
    """按 (user_id, conv_id, ref_id) 精确读取单条外置工具结果供 Hook 校验。"""
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    clean_ref = (ref_id or "").strip()
    if not clean_ref:
        return None
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachToolResult).where(
                    CoachToolResult.user_id == uid,
                    CoachToolResult.conv_id == cid,
                    CoachToolResult.ref_id == clean_ref,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        parsed_data: Any = _parse_json_dict(row.payload_json)
        if parsed_data is None:
            parsed_data = row.payload_json
        return {
            "refId": str(row.ref_id),
            "userId": int(row.user_id),
            "convId": str(row.conv_id),
            "messageId": int(row.message_id),
            "messageSeq": int(row.message_seq),
            "stepIdx": int(row.step_idx),
            "tool": str(row.tool_name),
            "recallMode": str(row.recall_mode),
            "incognito": bool(row.incognito),
            "notesRevision": int(row.notes_revision) if row.notes_revision is not None else None,
            "summary": str(row.summary or ""),
            "data": parsed_data,
            "snapshotAt": fmt_utc_iso(row.created_at),
        }
