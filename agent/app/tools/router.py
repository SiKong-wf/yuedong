"""多轮上下文感知的工具路由器与候选商品指代解析器。

解决纯关键词正则路由在多轮省略指代场景下的漏挂载问题：
- Turn 1: "帮我看一下跑鞋" -> 挂载商城工具，记录候选商品有序列表与 activeDomain="shop"
- Turn 2: "第二双还有大一码的吗" -> 结合会话任务态与指代信号继续挂载商城工具，并解析指代候选 #2
- Turn 3: "就要第二双，帮我用最省钱的方式拍下" -> 挂载商城工具并注入候选商品 ID 锚点
- Turn 4: "算了不买了，帮我记录今天跑步半小时" -> 检测话题切换，自动退出商城任务态以节省 Token

支持三种策略供评测对照：
- "context"（默认）：角色/无痕裁剪 + 关键词 + 会话任务态/指代延续 + 轻量语义意图兜底
- "keyword"：旧版纯关键词正则路由（保留作为消融基线）
- "full"：全量挂载当前角色允许的全部工具（保留作为上限对照）
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# 旧版关键词（保留用于 keyword 基线对照）
LEGACY_SHOP_PATTERN = re.compile(
    r"商品|装备|跑鞋|护膝|哑铃|瑜伽垫|筋膜枪|买|购买|商城|优惠券|领券|券|秒杀|折扣|划算|便宜|下单|订单|支付|取消单",
    re.IGNORECASE,
)

# 扩展商城意图词（覆盖自然口语拍下/比价/尺码/有货/常见运动装备）
SHOP_KEYWORD_PATTERN = re.compile(
    r"商品|装备|跑鞋|运动鞋|鞋子?|护膝|护踝|哑铃|壶铃|瑜伽垫|筋膜枪|跳绳|水壶|运动服|速干衣|压缩裤|袜子|运动包|心率带|手表"
    r"|买|购买|拍下|拍一|入手|加购|商城|优惠券|领券|用券|券|秒杀|抢购|折扣|打折|满减|立减|划算|便宜|省钱|最省|最低价|比价|实付"
    r"|下单|订单|支付|付款|结账|取消单|退单|尺码|码数|大一码|小一码|鞋码|有货|缺货|库存|现货|多少钱|价格|原价|贵不贵|包邮",
    re.IGNORECASE,
)

# 多轮指代与延续信号（仅当当前会话处于商城任务态时触发）
SHOP_CONTINUATION_PATTERN = re.compile(
    r"第[一二三四五六七八九十\d]+[双个件款条张套]|"
    r"这[双个件款条]|那[双个件款条]|上面那|刚才那|前面那|最后一个|最便宜那|最贵那|"
    r"就[要选买拍用它]|选[第这那]|换[一成第这那]|来[一两三\d][双个件]|要[一两三\d][双个件]|"
    r"怎么买|怎么拍|帮我拍|帮我弄|划算|值不值|哪个好|哪双|哪款|区别|对比|详情|参数|评价|尺码|码|大小|颜色|有货|库存|能用吗|怎么用|再看看|还有别的吗",
    re.IGNORECASE,
)

# 显式取消购买/退出商城意图（优先级高于 SHOP_KEYWORD_PATTERN，防止“不买了”误触发“买”）
EXPLICIT_SHOP_CANCEL_PATTERN = re.compile(
    r"算了不买|不买了|先不买|不要买了|不想买|不看了|换个话题|不说装备",
    re.IGNORECASE,
)

# 显式退出商城/切换话题信号
SHOP_EXIT_PATTERN = re.compile(
    r"算了不买|不买了|先不买|换个话题|不说装备|"
    r"帮我打卡|记录.*?(跑步|游泳|骑行|快走|力量|瑜伽|跳绳|爬山|篮球|羽毛球)|"
    r"签个?到|每日签到|排行榜|赛季榜|前十|前10|距离第|排名|今日积分|今天积分|积分规则|"
    r"训练计划|周计划|排课|课表|健康档案|伤病|膝盖疼|记住|以后改成|忘掉|删掉记忆",
    re.IGNORECASE,
)

# 轻量语义意图锚点（捕获无显式关键词的冷启动导购表达，如“给我挑一件合适的”、“哪个更值”）
SHOP_INTENT_EXEMPLARS: tuple[str, ...] = (
    "帮我挑一个合适的运动好物推荐一下",
    "我想选个实用的运动配件看看哪个更值",
    "给我来一件性价比高一点的",
    "看看最近有什么特价福利活动可以抢",
    "哪一个更省钱更划算怎么凑单",
    "我的未付款记录怎么结账或者取消",
)

ORDINAL_MAP: dict[str, int] = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

ORDINAL_PATTERN = re.compile(r"第([一二三四五六七八九十\d]+)[双个件款条张套]?")

SHOP_TOOL_NAMES = frozenset({
    "search_gear_and_deals",
    "calc_best_deal",
    "get_my_orders_and_coupons",
    "propose_shop_action",
})

TASK_STATE_SCHEMA_VERSION = 1
TASK_STATE_MAX_IDLE_SEQ = 12  # 约 6 轮问答未再触发商城后自动过期
TASK_STATE_MAX_IDLE_SECONDS = 1800  # 超过 30 分钟未碰该任务自动过期
TASK_STATE_MAX_CANDIDATES = 8  # 严格裁剪候选数量，防止撑大主表与浪费 Token


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_utc_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _new_task_id() -> str:
    return f"t_{uuid.uuid4().hex[:8]}"


def sanitize_task_state(task_state: Any) -> dict[str, Any] | None:
    """安全清洗与版本校验 task_state；版本不兼容或脏结构安静丢弃返回 None，绝不拖垮对话主链路。"""
    if not isinstance(task_state, dict):
        return None
    try:
        if "v" in task_state:
            raw_v = task_state.get("v")
            if isinstance(raw_v, bool) or raw_v != TASK_STATE_SCHEMA_VERSION:
                return None

        active_domain = task_state.get("activeDomain")
        if not isinstance(active_domain, str) or not active_domain.strip():
            return None

        clean: dict[str, Any] = {
            "v": TASK_STATE_SCHEMA_VERSION,
            "activeDomain": active_domain.strip()[:32],
            "updatedAtSeq": max(0, _safe_int(task_state.get("updatedAtSeq"), 0)),
        }

        raw_tid = task_state.get("taskId")
        if isinstance(raw_tid, str) and raw_tid.strip():
            clean["taskId"] = raw_tid.strip()[:40]

        raw_updated_at = task_state.get("updatedAt")
        if isinstance(raw_updated_at, str) and raw_updated_at.strip():
            clean["updatedAt"] = raw_updated_at.strip()[:40]

        raw_candidates = task_state.get("candidates")
        if isinstance(raw_candidates, list):
            clean_candidates: list[dict[str, Any]] = []
            for item in raw_candidates[:TASK_STATE_MAX_CANDIDATES]:
                if not isinstance(item, dict):
                    continue
                pid = _safe_int(item.get("productId"), 0)
                if pid <= 0:
                    continue
                stock_raw = item.get("stock")
                stock_val = (
                    int(stock_raw)
                    if isinstance(stock_raw, (int, float)) and not isinstance(stock_raw, bool)
                    else None
                )
                seckill_raw = item.get("seckillId")
                seckill_val = _safe_int(seckill_raw, 0) if seckill_raw is not None else 0
                clean_candidates.append({
                    "index": len(clean_candidates) + 1,
                    "productId": pid,
                    "name": str(item.get("name") or "").strip()[:80],
                    "priceYuan": str(item.get("priceYuan") or "").strip()[:24],
                    "stock": stock_val,
                    "seckillId": seckill_val if seckill_val > 0 else None,
                })
            if clean_candidates:
                clean["candidates"] = clean_candidates

        raw_selected = task_state.get("selectedProduct")
        if isinstance(raw_selected, dict):
            sel_pid = _safe_int(raw_selected.get("productId"), 0)
            if sel_pid > 0:
                clean["selectedProduct"] = {
                    "productId": sel_pid,
                    "name": str(raw_selected.get("name") or "").strip()[:80],
                }

        return clean
    except Exception:  # noqa: BLE001 - 任何脏数据都安全降级丢弃
        return None


def _is_task_state_expired(
    state: dict[str, Any],
    *,
    current_seq: int | None = None,
    now: datetime | None = None,
) -> bool:
    """检查任务态是否已因消息轮次间隔或时间超窗而失效。"""
    updated_seq = _safe_int(state.get("updatedAtSeq"), 0)
    if current_seq is not None and updated_seq > 0 and (current_seq - updated_seq) > TASK_STATE_MAX_IDLE_SEQ:
        return True
    raw_updated_at = state.get("updatedAt")
    if raw_updated_at is not None:
        parsed_dt = _parse_utc_iso(raw_updated_at)
        if parsed_dt is None:
            return True
        ref_now = now or datetime.now(timezone.utc)
        if (ref_now - parsed_dt).total_seconds() > TASK_STATE_MAX_IDLE_SECONDS:
            return True
    return False


@dataclass
class RouteDecision:
    """工具路由决策结果（附可观测原因与候选商品指代解析）。"""

    tools: list[dict[str, Any]]
    shop_mounted: bool
    reason: str
    strategy: str = "context"
    resolved_candidate: dict[str, Any] | None = None
    context_hint: str = ""
    candidates: list[dict[str, Any]] = field(default_factory=list)


def _char_bigrams(text: str) -> dict[str, float]:
    clean = re.sub(r"\s+", "", (text or "").lower())
    if len(clean) < 2:
        return {clean: 1.0} if clean else {}
    vec: dict[str, float] = {}
    for i in range(len(clean) - 1):
        bg = clean[i : i + 2]
        vec[bg] = vec.get(bg, 0.0) + 1.0
    return vec


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(val * b.get(k, 0.0) for k, val in a.items())
    if dot <= 0:
        return 0.0
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


_EXEMPLAR_VECS = [_char_bigrams(s) for s in SHOP_INTENT_EXEMPLARS]


def semantic_shop_score(message: str) -> float:
    """计算与商城导购语义样本的最大余弦相似度（轻量零外部调用兜底）。"""
    q_vec = _char_bigrams(message)
    if not q_vec:
        return 0.0
    return max((_cosine(q_vec, ev) for ev in _EXEMPLAR_VECS), default=0.0)


def extract_ordinal_index(message: str) -> int | None:
    """从自然语言中提取有序候选序号（如“第二双” -> 2，“第1个” -> 1）。"""
    m = ORDINAL_PATTERN.search(message or "")
    if not m:
        return None
    raw = m.group(1)
    if raw.isdigit():
        idx = int(raw)
        return idx if 1 <= idx <= 20 else None
    return ORDINAL_MAP.get(raw)


def resolve_candidate_reference(
    message: str,
    task_state: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """根据用户本轮指代与会话候选列表，解析目标商品。"""
    state = sanitize_task_state(task_state)
    if state is None:
        return None
    candidates = state.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        selected = state.get("selectedProduct")
        return selected if isinstance(selected, dict) else None

    idx = extract_ordinal_index(message)
    if idx is not None and 1 <= idx <= len(candidates):
        cand = candidates[idx - 1]
        if isinstance(cand, dict):
            return cand

    msg = message or ""
    if "最后" in msg:
        cand = candidates[-1]
        if isinstance(cand, dict):
            return cand

    # 商品名子串命中
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        name = str(cand.get("name") or "").strip()
        if name and len(name) >= 2 and name in msg:
            return cand

    # 已有已选商品且本轮出现单数代词
    selected = state.get("selectedProduct")
    if isinstance(selected, dict) and re.search(r"这[双个件款]|那[双个件款]|就它|直接买|帮我拍|用券|下单", msg):
        return selected
    return None


def is_shop_state_active(
    task_state: dict[str, Any] | None,
    *,
    current_seq: int | None = None,
    history: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> bool:
    """判断当前会话是否仍处于有效的商城上下文中（同时检查版本合法性、seq 间隔与 30 分钟时间窗口）。"""
    state = sanitize_task_state(task_state)
    if state is not None and state.get("activeDomain") == "shop":
        if not _is_task_state_expired(state, current_seq=current_seq, now=now):
            return True

    # 兜底：若 task_state 尚未持久化，检查最近 2 条 assistant 历史消息是否刚调用过商城工具
    if history:
        assistant_checked = 0
        for row in reversed(history):
            if row.get("role") != "assistant":
                continue
            assistant_checked += 1
            steps = row.get("steps") or []
            if any(isinstance(s, dict) and s.get("tool") in SHOP_TOOL_NAMES for s in steps):
                return True
            if assistant_checked >= 2:
                break
    return False


def build_shop_context_hint(
    task_state: dict[str, Any] | None,
    resolved: dict[str, Any] | None,
    *,
    current_seq: int | None = None,
    now: datetime | None = None,
) -> str:
    """生成追加在队尾动态消息中的极简商品上下文锚点（不破坏 Prefix KV Cache）。"""
    state = sanitize_task_state(task_state)
    if state is None or _is_task_state_expired(state, current_seq=current_seq, now=now):
        return ""
    guard_note = "；仅当用户继续挑选/购买这些商品时参考，若已换话题请忽略，下单前请以实时价格库存为准"
    candidates = state.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        selected = state.get("selectedProduct")
        if isinstance(selected, dict) and selected.get("productId"):
            return (
                f"[会话商品上下文：当前关注 {selected.get('name')} (productId={selected.get('productId')})"
                f"{guard_note}]"
            )
        return ""

    parts: list[str] = []
    for idx, c in enumerate(candidates[:6], start=1):
        if not isinstance(c, dict) or not c.get("productId"):
            continue
        sk = f", 秒杀seckillId={c['seckillId']}" if c.get("seckillId") else ""
        price = c.get("priceYuan") or ""
        parts.append(f"#{idx} {c.get('name')}(productId={c.get('productId')}{sk} {price})".strip())
    if not parts:
        return ""

    hint = "[会话商品上下文：" + "；".join(parts)
    if isinstance(resolved, dict) and resolved.get("productId"):
        hint += f"｜本轮指代可能为：{resolved.get('name')}(productId={resolved.get('productId')})"
    hint += f"{guard_note}]"
    return hint


def should_mount_shop_tools(
    user_message: str,
    *,
    task_state: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
    current_seq: int | None = None,
    strategy: str = "context",
) -> tuple[bool, str, dict[str, Any] | None]:
    """判定是否挂载商城工具包，返回 (是否挂载, 触发原因, 解析出的指代商品)。"""
    msg = (user_message or "").strip()

    if strategy == "full":
        resolved = resolve_candidate_reference(msg, task_state)
        return True, "full_strategy", resolved

    if strategy == "keyword":
        hit = bool(LEGACY_SHOP_PATTERN.search(msg))
        return hit, ("legacy_keyword" if hit else "none"), None

    # context 策略（默认）
    if EXPLICIT_SHOP_CANCEL_PATTERN.search(msg):
        return False, "explicit_shop_cancel", None

    has_shop_kw = bool(SHOP_KEYWORD_PATTERN.search(msg))
    has_exit = bool(SHOP_EXIT_PATTERN.search(msg))

    if has_shop_kw and not (has_exit and not re.search(r"买|下单|秒杀|领券|优惠券|商品|装备|跑鞋|护膝", msg)):
        resolved = resolve_candidate_reference(msg, task_state)
        return True, "shop_keyword", resolved

    active_shop = is_shop_state_active(task_state, current_seq=current_seq, history=history)
    if active_shop:
        if has_exit:
            return False, "topic_switched", None
        resolved = resolve_candidate_reference(msg, task_state)
        if resolved is not None or SHOP_CONTINUATION_PATTERN.search(msg):
            return True, "context_continuation", resolved
        # 简短追问（如“包邮吗”“发什么快递”“有黑色的吗”）在商城上下文内保持延续
        if len(msg) <= 24:
            return True, "context_short_followup", resolved

    if not has_exit and semantic_shop_score(msg) >= 0.24:
        return True, "semantic_fallback", None

    return False, "none", None


def update_task_state_from_turn(
    prev_state: dict[str, Any] | None,
    *,
    user_message: str,
    steps: list[dict[str, Any]],
    current_seq: int,
    resolved_candidate: dict[str, Any] | None = None,
    preferred_task_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """根据本轮工具执行结果和用户意图，更新会话任务态（带版本号、taskId、时间戳与字段瘦身）。"""
    clean_prev = sanitize_task_state(prev_state)
    state: dict[str, Any] = dict(clean_prev) if clean_prev is not None else {}
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    used_shop = False

    for step in steps:
        if not isinstance(step, dict):
            continue
        tool = step.get("tool")
        if tool not in SHOP_TOOL_NAMES:
            continue
        used_shop = True
        raw_res = step.get("result")
        parsed: dict[str, Any] = {}
        if isinstance(raw_res, str):
            try:
                obj = json.loads(raw_res)
                if isinstance(obj, dict):
                    parsed = obj
            except ValueError:
                parsed = {}
        elif isinstance(raw_res, dict):
            parsed = raw_res

        if tool == "search_gear_and_deals":
            products = parsed.get("products")
            if isinstance(products, list) and products:
                candidates: list[dict[str, Any]] = []
                for p in products[:TASK_STATE_MAX_CANDIDATES]:
                    if not isinstance(p, dict):
                        continue
                    pid = _safe_int(p.get("productId"), 0)
                    if pid <= 0:
                        continue
                    sk = p.get("seckill") if isinstance(p.get("seckill"), dict) else None
                    sk_id = _safe_int(sk.get("seckillId"), 0) if sk else 0
                    stock_raw = p.get("stock")
                    stock_val = (
                        int(stock_raw)
                        if isinstance(stock_raw, (int, float)) and not isinstance(stock_raw, bool)
                        else None
                    )
                    candidates.append({
                        "index": len(candidates) + 1,
                        "productId": pid,
                        "name": str(p.get("name") or "").strip()[:80],
                        "priceYuan": str(p.get("priceYuan") or "").strip()[:24],
                        "stock": stock_val,
                        "seckillId": sk_id if sk_id > 0 else None,
                    })
                if candidates:
                    state["v"] = TASK_STATE_SCHEMA_VERSION
                    state["taskId"] = (preferred_task_id or "").strip()[:40] or _new_task_id()
                    state["activeDomain"] = "shop"
                    state["candidates"] = candidates
                    state.pop("selectedProduct", None)
                    state["updatedAtSeq"] = int(current_seq)
                    state["updatedAt"] = now_iso
        elif tool == "calc_best_deal":
            pid = _safe_int(parsed.get("productId"), 0)
            if pid > 0:
                state["v"] = TASK_STATE_SCHEMA_VERSION
                state["taskId"] = state.get("taskId") or (preferred_task_id or "").strip()[:40] or _new_task_id()
                state["activeDomain"] = "shop"
                state["selectedProduct"] = {
                    "productId": pid,
                    "name": str(parsed.get("productName") or "").strip()[:80],
                }
                state["updatedAtSeq"] = int(current_seq)
                state["updatedAt"] = now_iso
        elif tool in ("get_my_orders_and_coupons", "propose_shop_action"):
            state["v"] = TASK_STATE_SCHEMA_VERSION
            state["taskId"] = state.get("taskId") or (preferred_task_id or "").strip()[:40] or _new_task_id()
            state["activeDomain"] = "shop"
            state["updatedAtSeq"] = int(current_seq)
            state["updatedAt"] = now_iso
            args = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
            arg_pid = _safe_int(args.get("product_id"), 0)
            if arg_pid > 0:
                state["selectedProduct"] = {
                    "productId": arg_pid,
                    "name": str(args.get("product_name") or "").strip()[:80],
                }

    if used_shop:
        return sanitize_task_state(state)

    # 本轮未使用商城工具：若用户显式切换话题或任务态过期则清理
    if state.get("activeDomain") == "shop":
        if EXPLICIT_SHOP_CANCEL_PATTERN.search(user_message or ""):
            return None
        if SHOP_EXIT_PATTERN.search(user_message or "") and not SHOP_KEYWORD_PATTERN.search(user_message or ""):
            return None
        if _is_task_state_expired(state, current_seq=current_seq, now=now_dt):
            return None
        if isinstance(resolved_candidate, dict):
            res_pid = _safe_int(resolved_candidate.get("productId"), 0)
            if res_pid > 0:
                state["v"] = TASK_STATE_SCHEMA_VERSION
                state["taskId"] = state.get("taskId") or _new_task_id()
                state["selectedProduct"] = {
                    "productId": res_pid,
                    "name": str(resolved_candidate.get("name") or "").strip()[:80],
                }
                state["updatedAtSeq"] = int(current_seq)
                state["updatedAt"] = now_iso
        return sanitize_task_state(state)

    return sanitize_task_state(state)
