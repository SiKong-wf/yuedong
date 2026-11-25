"""问题路由：规则优先，规则未命中时用 LLM 兜底，失败回退 General。

在架构中的角色：Coordinator 在拿到租约和上下文后先决定走哪条专家链。规则路由零延迟，
覆盖积分/排名/记录/商品、训练计划、伤病安全等高频词；只有规则完全未命中才调用 LLM，
避免每个问题都多一次模型调用。

被谁调用：app/chat_service.py 的 chat_events。
依赖：app.llm.chat_json、config.settings。
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .config import settings
from .llm import chat_json

logger = logging.getLogger(__name__)

ROUTES = frozenset({"data", "safety", "training", "general"})

# 顺序即优先级：数据 > 明确的安全问题 > 训练计划 > 宽泛安全词。
# “训练/动作”这类词单独出现时可能是安全问题（如“这个动作安全吗”），
# 只有出现“计划/安排/怎么练/组数”等明确要计划的词才优先走 training。
DATA_KEYWORDS = ("积分", "排名", "运动记录", "商品", "优惠券", "订单", "榜单")
TRAINING_KEYWORDS = ("训练计划", "计划", "训练", "怎么练", "安排", "强度", "动作", "组数", "次数")
STRONG_TRAINING_KEYWORDS = ("训练计划", "计划", "安排", "怎么练", "组数", "次数")
SAFETY_KEYWORDS = ("疼", "痛", "伤", "受伤", "风险", "禁忌", "能不能", "可以吗", "安全", "心脏")


@dataclass(frozen=True)
class RouteDecision:
    """一次路由结果；needs_* 供后续 Safety/Training 链路使用。"""

    route: str
    needs_data: bool
    needs_safety: bool
    reason: str
    source: str

    def event_data(self) -> dict:
        """转成 SSE `route` 事件的数据体。"""
        return {
            "route": self.route,
            "needs_data": self.needs_data,
            "needs_safety": self.needs_safety,
            "reason": self.reason,
            "source": self.source,
        }


ROUTER_SYSTEM = """你是悦动运动平台的请求路由器。把用户问题分到以下之一：
- data：积分、排名、运动记录、商品、优惠券、订单、榜单；
- safety：疼痛、伤病、风险、禁忌、能不能做某动作；
- training：训练计划、怎么练、安排、强度；
- general：寒暄、一般健身知识、平台使用说明、其他。
只输出 JSON：
{"route":"data|safety|training|general","needs_data":true,"needs_safety":false,"reason":"简短原因"}"""


def rule_route(message: str) -> RouteDecision | None:
    """零延迟关键词路由；未命中返回 None。"""
    text = message.lower()
    if any(keyword in text for keyword in DATA_KEYWORDS):
        return RouteDecision("data", False, False, "命中数据查询关键词", "rule")
    has_safety = any(keyword in text for keyword in SAFETY_KEYWORDS)
    has_strong_training = any(keyword in text for keyword in STRONG_TRAINING_KEYWORDS)
    if has_safety and not has_strong_training:
        return RouteDecision("safety", False, True, "命中伤病安全关键词", "rule")
    if any(keyword in text for keyword in TRAINING_KEYWORDS):
        return RouteDecision("training", True, True, "命中训练计划关键词", "rule")
    if has_safety:
        return RouteDecision("safety", False, True, "命中伤病安全关键词", "rule")
    return None


def _normalize(route: str, needs_data: bool, needs_safety: bool) -> tuple[bool, bool]:
    """按路由修正依赖标记，避免模型给出自相矛盾的组合。"""
    if route == "training":
        return True, True
    if route == "safety":
        return False, True
    if route == "data":
        return False, False
    return needs_data, needs_safety


async def llm_route(message: str) -> RouteDecision:
    """让模型在规则未命中时做一次 JSON 路由；输出非法时抛 ValueError。"""
    data = await chat_json(
        ROUTER_SYSTEM,
        message,
        max_tokens=120,
        timeout=settings.router_timeout,
        json_mode=True,
    )
    route = str(data.get("route") or "").strip().lower()
    if route not in ROUTES:
        raise ValueError(f"未知路由：{route}")
    needs_data = bool(data.get("needs_data"))
    needs_safety = bool(data.get("needs_safety"))
    needs_data, needs_safety = _normalize(route, needs_data, needs_safety)
    reason = str(data.get("reason") or "").strip() or "LLM 路由"
    return RouteDecision(route, needs_data, needs_safety, reason, "llm")


async def route_query(
        message: str,
        router: Callable[[str], Awaitable[RouteDecision]] | None = None,
) -> RouteDecision:
    """先规则、再 LLM；LLM 失败统一回退 general，保证聊天不中断。"""
    decision = rule_route(message)
    if decision is not None:
        return decision
    try:
        return await (router or llm_route)(message)
    except Exception as exc:
        logger.warning("LLM 路由失败，回退 general：%s", exc)
        return RouteDecision("general", False, False, f"路由失败：{exc}", "fallback")
