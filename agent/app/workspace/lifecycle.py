"""后台两阶段闲置记忆整理流水线（借鉴 OpenAI Codex Map-Reduce 思路）。

- 不在用户聊天时盲目每轮抽取；
- 后台协程定期巡检闲置 >= memory_idle_minutes 且非无痕、有足够新对话的会话：
  Stage 1（单会话整段提取）：读水位之后完整对话 -> 提炼隐式偏好/体感候选 + 健康信号 + 1 句会话简述；
  Stage 2（用户级串行整合）：持用户锁对比已有目录 -> 脏检查无变化直接跳过 -> 增量 add/update/retire 并重建目录；
- 同时执行过期与久未用笔记的优雅淡出（移入 retired/）。
"""

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI

from ..config import settings
from ..engine.hooks import validate_note_content
from .conv_store import get_conversation, list_conversations, list_messages
from .health_store import add_proposal, read_health
from .memory_store import (
    get_daily_extract_count,
    get_extract_watermark,
    increment_daily_extract_count,
    read_index,
    record_session_summary,
    retire_note,
    retire_stale_notes,
    save_note,
    set_extract_watermark,
)
from .models import ALLOWED_NOTE_TYPES
from .sandbox import atomic_write_json, read_json, safe_join, utcnow

logger = logging.getLogger(__name__)

STAGE1_SYSTEM = """你是悦动 AI 运动教练的后台记忆提取员（Stage 1）。
请阅读用户一段已经结束的对话，只提炼“后端业务数据库查不到、但未来多轮对话有价值”的稳定信息。

四类允许提取的笔记（必须是用户本人的情况，帮亲友/父母问的一律忽略！）：
- profile：基础条件、可用器械、回答风格偏好
- feedback：用户纠正或否定过的排课/建议习惯（必须写清 why 原话原因 和 how_to_apply 适用边界）
- goal：带期限的阶段运动目标
- episode：近期体感反馈或临时日程（如跑完小腿紧、本周出差，带 expires YYYY-MM-DD）

严格排除清单（绝对禁止提取）：
- 积分、排名、连签天数、运动打卡记录与时长、优惠券、订单、商品价格库存
- 一次性任务或普通科普、密码/Token/手机号/身份证
- 非用户本人（帮父母/朋友/同事问的）

如果用户提到了本人新的伤病、疼痛禁忌或旧伤康复，放进 health_signals（不要放进 candidates，绝不直接改健康档案）。
只输出严格 JSON：
{
  "candidates": [
    {"type":"profile|feedback|goal|episode","title":"不超过20字","hook":"一句钩子","body":"详细内容","why":"用户原话或触发原因","how_to_apply":"下次怎么套用","expires":null}
  ],
  "health_signals": [
    {"kind":"add|update|resolve","part":"部位","description":"情况描述","forbidden_actions":[],"safe_alternatives":[]}
  ],
  "session_summary": "不超过60字的本次对话主题与进展简述"
}
没有新信息时 candidates 和 health_signals 输出空数组。"""

STAGE2_SYSTEM = """你是悦动 AI 运动教练的记忆整合员（Stage 2）。
你会看到该用户当前的 MEMORY.md 目录页，以及新提取的候选条目 candidates。
请做增量去重与整合，输出要执行的操作列表 ops：
- add：真正新增且与目录中不重复的条目；
- update：补充或修正目录中已有 slug 的条目；
- retire：某条旧 slug 已被新事实取代。
如果候选都已存在于目录中或毫无长期价值，输出 {"ops":[]}。
只输出严格 JSON：
{"ops":[{"op":"add|update|retire","slug":"update/retire时必填已有slug","type":"profile|feedback|goal|episode","title":"...","hook":"...","body":"...","why":"...","how_to_apply":"...","expires":null}]}"""


def _parse_json_obj(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


async def _call_json_llm(system_prompt: str, user_prompt: str, max_tokens: int = 1200) -> dict[str, Any]:
    if not settings.deepseek_api_key:
        return {}
    client = AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )
    resp = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0,
        max_tokens=max_tokens,
        response_format={"type": "json_object"},
    )
    content = (resp.choices[0].message.content or "") if resp.choices else ""
    return _parse_json_obj(content)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    raw = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _is_conversation_eligible(user_id: int, conv: dict[str, Any], now: datetime) -> bool:
    """Codex 风格多道门槛：跳过无痕、活跃中、太老、新消息不足的会话。"""
    if conv.get("incognito"):
        return False
    last_dt = _parse_iso(conv.get("lastMessageAt"))
    if last_dt is None:
        return False
    idle_delta = now - last_dt
    if idle_delta < timedelta(minutes=settings.memory_idle_minutes):
        return False
    if idle_delta > timedelta(days=30):
        return False

    conv_id = str(conv.get("id") or "")
    watermark = get_extract_watermark(user_id, conv_id)
    last_seq = int(conv.get("lastSeq") or 0)
    if last_seq <= watermark:
        return False
    msgs = list_messages(user_id, conv_id, after_seq=watermark, limit=100, exclude_private=True)
    user_turns = sum(1 for m in msgs if m.get("role") == "user")
    return user_turns >= settings.memory_min_new_user_turns or bool(watermark and msgs)


async def extract_session_stage1(
    user_id: int,
    conv_id: str,
    *,
    llm_caller=_call_json_llm,
) -> dict[str, Any] | None:
    """Stage 1：读取水位之后完整对话（过滤工具原始 JSON），产出候选并暂存 _stage1/。"""
    watermark = get_extract_watermark(user_id, conv_id)
    conv = get_conversation(user_id, conv_id)
    stage1_path = safe_join(user_id, "_stage1", f"{conv_id}.json")
    if not conv or conv.get("incognito") or stage1_path.exists():
        return None
    today_str = utcnow().strftime("%Y-%m-%d")
    daily_limit = max(1, int(settings.memory_daily_max_extractions_per_user))
    if get_daily_extract_count(user_id, today_str) >= daily_limit:
        logger.info("后台记忆抽取达到当日配额上限 user=%s limit=%s", user_id, daily_limit)
        return None
    msgs = list_messages(user_id, conv_id, after_seq=watermark, limit=60,
                         oldest_first=True, exclude_private=True)
    if not msgs:
        return None

    transcript_lines: list[str] = []
    for m in msgs:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(m.get("content") or "").strip()
        if content:
            transcript_lines.append(f"[{m.get('seq')}][{role}] {content[:800]}")
    if not transcript_lines:
        return None

    health = read_health(user_id)
    prompt = (
        f"已有健康档案摘要：\n{health.raw_markdown[:800] or '（空）'}\n\n"
        f"本次待提取对话：\n" + "\n".join(transcript_lines)
    )
    data = await llm_caller(STAGE1_SYSTEM, prompt, 1200)
    max_seq = int(msgs[-1].get("seq") or watermark)
    if not isinstance(data.get("candidates"), list) or not all(isinstance(c, dict) for c in data["candidates"]):
        return None
    if not isinstance(data.get("health_signals", []), list):
        return None
    latest = get_conversation(user_id, conv_id)
    if not latest or latest.get("incognito"):
        return None

    summary = str(data.get("session_summary") or "").strip()
    if summary:
        await record_session_summary(user_id, conv_id, summary)

    # 健康信号绝不直接改 HEALTH.md，仅写入待确认提案
    for sig in (data.get("health_signals") or [])[:3]:
        if isinstance(sig, dict) and (sig.get("part") or sig.get("description")):
            await add_proposal(user_id, sig, source=f"stage1:{conv_id}")

    candidates = [c for c in (data.get("candidates") or []) if isinstance(c, dict)]
    if candidates:
        atomic_write_json(stage1_path, {"conversationId": conv_id, "until": max_seq, "candidates": candidates})
    await set_extract_watermark(user_id, conv_id, max_seq)
    await increment_daily_extract_count(user_id, today_str)
    return {"candidates": candidates, "session_summary": summary}


async def consolidate_user_stage2(
    user_id: int,
    *,
    llm_caller=_call_json_llm,
) -> int:
    """Stage 2：收集 _stage1 候选，脏检查无新候选则直接退出，否则增量整合并重建目录。"""
    stage1_dir = safe_join(user_id, "_stage1")
    if not stage1_dir.exists():
        return 0
    files = sorted(stage1_dir.glob("*.json"))
    if not files:
        return 0

    all_candidates: list[dict[str, Any]] = []
    for f in files:
        payload = read_json(f, {})
        if not isinstance(payload.get("candidates"), list):
            return 0
        for c in payload.get("candidates") or []:
            if isinstance(c, dict):
                all_candidates.append(c)

    if not all_candidates:
        for f in files:
            f.unlink(missing_ok=True)
        return 0

    current_index = read_index(user_id)
    prompt = (
        f"当前目录页 MEMORY.md：\n{current_index}\n\n"
        f"新提取的候选记忆：\n{json.dumps(all_candidates, ensure_ascii=False, indent=2)}"
    )
    result = await llm_caller(STAGE2_SYSTEM, prompt, 1200)
    ops = result.get("ops")
    if not isinstance(ops, list) or not all(isinstance(op, dict)
            and op.get("op") in {"add", "update", "retire"} for op in ops):
        return 0

    applied = 0
    for op in ops:
        if not isinstance(op, dict):
            continue
        action = str(op.get("op") or "").lower()
        if action == "retire" and op.get("slug"):
            if await retire_note(user_id, str(op["slug"])):
                applied += 1
        elif action in ("add", "update"):
            note_type = str(op.get("type") or "profile").lower()
            if note_type not in ALLOWED_NOTE_TYPES:
                continue
            title = str(op.get("title") or "").strip()
            body = str(op.get("body") or "").strip()
            why = str(op.get("why") or "").strip()
            how = str(op.get("how_to_apply") or "").strip()
            err = validate_note_content(note_type, title, body, why, how)
            if err:
                logger.info("Stage2 跳过违规候选 user=%s reason=%s", user_id, err)
                continue
            await save_note(
                user_id,
                note_type=note_type,
                title=title,
                hook=str(op.get("hook") or "").strip(),
                body=body,
                why=why,
                how_to_apply=how,
                slug=str(op.get("slug") or "").strip() or None,
                expires=str(op.get("expires") or "").strip() or None,
            )
            applied += 1

    if applied == len(ops):
        for f in files:
            f.unlink(missing_ok=True)
    return applied


async def run_lifecycle_pass() -> dict[str, int]:
    """扫描所有用户目录，执行一次闲置提取 + 增量整合 + 过期淡出。"""
    users_dir = settings.data_path / "users"
    if not users_dir.exists():
        return {"extracted": 0, "consolidated": 0, "retired": 0}

    now = utcnow()
    extracted = 0
    consolidated = 0
    retired = 0

    for entry in sorted(users_dir.iterdir()):
        if not entry.is_dir() or not entry.name.isdigit():
            continue
        user_id = int(entry.name)
        try:
            convs = list_conversations(user_id, limit=50)
            for conv in convs:
                if _is_conversation_eligible(user_id, conv, now):
                    res = await extract_session_stage1(user_id, conv["id"])
                    if res is not None:
                        extracted += 1
            consolidated += await consolidate_user_stage2(user_id)
            retired += len(await retire_stale_notes(user_id))
        except Exception:
            logger.exception("后台记忆生命周期巡检异常 user=%s", user_id)

    return {"extracted": extracted, "consolidated": consolidated, "retired": retired}


async def lifecycle_worker_loop() -> None:
    """随 FastAPI lifespan 启动的轻量后台协程。"""
    interval = max(30, settings.memory_scan_interval_seconds)
    logger.info("coach memory lifecycle worker started (interval=%ss)", interval)
    while True:
        await asyncio.sleep(interval)
        try:
            stats = await run_lifecycle_pass()
            if any(stats.values()):
                logger.info("memory lifecycle pass stats=%s", stats)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("memory lifecycle worker error")
