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
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..config import settings
from ..engine.hooks import validate_note_content
from .conv_store import get_conversation, list_conversations, list_messages
from .health_store import add_proposal, read_health
from .memory_store import (
    get_daily_consolidate_count,
    get_daily_extract_count,
    get_extract_watermark,
    get_notes_revision,
    get_recent_rejected_notes,
    increment_daily_consolidate_count,
    increment_daily_extract_count,
    make_slug,
    read_index,
    record_session_summary,
    retire_note,
    retire_stale_notes,
    save_note,
    search_notes,
    set_extract_watermark,
)
from .models import ALLOWED_NOTE_TYPES
from .sandbox import atomic_write_json, read_json, safe_join, utcnow, utcnow_iso

logger = logging.getLogger(__name__)

MAX_STAGE2_ATTEMPTS = 3
_STATE_LOCK = threading.Lock()
_dirty_epoch: dict[int, int] = {}


def _lifecycle_state_path() -> Path:
    return settings.data_path / "_lifecycle_state.json"


def _load_lifecycle_state() -> dict[str, Any]:
    raw = read_json(_lifecycle_state_path(), {})
    if not isinstance(raw, dict):
        raw = {}
    users = raw.get("users")
    clean_users: dict[str, float] = {}
    if isinstance(users, dict):
        for k, v in users.items():
            if str(k).isdigit():
                try:
                    clean_users[str(int(k))] = float(v)
                except (TypeError, ValueError):
                    pass
    return {
        "users": clean_users,
        "lastStaleSweepAt": raw.get("lastStaleSweepAt"),
    }


def _save_lifecycle_state(state: dict[str, Any]) -> None:
    atomic_write_json(_lifecycle_state_path(), state)


def mark_user_dirty(
    user_id: int,
    *,
    ready_at: float | None = None,
    bump_epoch: bool = True,
) -> None:
    """将活跃用户登记到增量脏集（_lifecycle_state.json），避免后台巡检全量扫盘。

    同一用户连发多条消息时若已存在更早的触发时间，仅递增内存 epoch 防并发漏醒，零额外磁盘写。
    """
    uid = int(user_id)
    if uid <= 0:
        return
    uid_key = str(uid)
    target_ts = float(
        ready_at
        if ready_at is not None
        else (utcnow().timestamp() + max(1, settings.memory_idle_minutes) * 60.0)
    )
    with _STATE_LOCK:
        if bump_epoch:
            _dirty_epoch[uid] = _dirty_epoch.get(uid, 0) + 1
        state = _load_lifecycle_state()
        users = state["users"]
        existing = users.get(uid_key)
        if existing is not None and float(existing) <= target_ts:
            return
        users[uid_key] = target_ts
        _save_lifecycle_state(state)


def get_dirty_users() -> dict[int, float]:
    """返回当前脏集中的 {user_id: ready_at_timestamp}（用于监控与测试）。"""
    with _STATE_LOCK:
        state = _load_lifecycle_state()
        return {int(k): float(v) for k, v in state["users"].items()}


def _bootstrap_dirty_users_if_needed(now: datetime) -> dict[str, Any]:
    """首次升级缺少 _lifecycle_state.json 时，按目录活跃度一次性初始化脏集。"""
    with _STATE_LOCK:
        state_path = _lifecycle_state_path()
        if state_path.exists():
            return _load_lifecycle_state()

        users_map: dict[str, float] = {}
        users_dir = settings.data_path / "users"
        cutoff_ts = (now - timedelta(days=30)).timestamp()
        idle_sec = max(1, settings.memory_idle_minutes) * 60.0
        if users_dir.exists():
            for entry in sorted(users_dir.iterdir()):
                if not entry.is_dir() or not entry.name.isdigit():
                    continue
                uid = int(entry.name)
                stage1_dir = entry / "_stage1"
                if stage1_dir.exists() and any(stage1_dir.glob("*.json")):
                    users_map[str(uid)] = 0.0
                    continue
                idx_file = entry / "conversations" / "index.json"
                if not idx_file.exists():
                    continue
                try:
                    if idx_file.stat().st_mtime < cutoff_ts:
                        continue
                except OSError:
                    continue
                earliest: float | None = None
                for conv in list_conversations(uid, limit=50):
                    if conv.get("incognito"):
                        continue
                    conv_id = str(conv.get("id") or "")
                    if int(conv.get("lastSeq") or 0) <= get_extract_watermark(uid, conv_id):
                        continue
                    last_dt = _parse_iso(conv.get("lastMessageAt"))
                    if last_dt is None or (now - last_dt) > timedelta(days=30):
                        continue
                    ready_ts = last_dt.timestamp() + idle_sec
                    if earliest is None or ready_ts < earliest:
                        earliest = ready_ts
                if earliest is not None:
                    users_map[str(uid)] = earliest

        state = {"users": users_map, "lastStaleSweepAt": None}
        _save_lifecycle_state(state)
        return state


def _compute_next_dirty_ready_ts(user_id: int, now: datetime) -> float | None:
    """计算该用户本轮整理后是否仍需留在脏集；返回 None 表示已全部处理完毕可移出。"""
    today_str = now.strftime("%Y-%m-%d")
    daily_limit = max(1, int(settings.memory_daily_max_extractions_per_user))

    stage1_dir = safe_join(user_id, "_stage1")
    if stage1_dir.exists() and any(stage1_dir.glob("*.json")):
        if get_daily_consolidate_count(user_id, today_str) >= daily_limit:
            return now.timestamp() + 3600.0
        return now.timestamp()

    idle_delta_req = timedelta(minutes=settings.memory_idle_minutes)
    earliest: float | None = None
    extract_quota_hit = get_daily_extract_count(user_id, today_str) >= daily_limit
    for conv in list_conversations(user_id, limit=50):
        if conv.get("incognito"):
            continue
        last_dt = _parse_iso(conv.get("lastMessageAt"))
        if last_dt is None or (now - last_dt) > timedelta(days=30):
            continue
        conv_id = str(conv.get("id") or "")
        watermark = get_extract_watermark(user_id, conv_id)
        if int(conv.get("lastSeq") or 0) <= watermark:
            continue
        msgs = list_messages(user_id, conv_id, after_seq=watermark, limit=100, exclude_private=True)
        user_turns = sum(1 for m in msgs if m.get("role") == "user")
        if not (user_turns >= settings.memory_min_new_user_turns or bool(watermark and msgs)):
            continue
        if (now - last_dt) < idle_delta_req:
            ready_ts = (last_dt + idle_delta_req).timestamp()
        elif extract_quota_hit:
            ready_ts = now.timestamp() + 3600.0
        else:
            ready_ts = now.timestamp()
        if earliest is None or ready_ts < earliest:
            earliest = ready_ts
    return earliest


def _finalize_dirty_user(
    user_id: int,
    *,
    epoch_before: int,
    now: datetime,
    failed: bool,
) -> None:
    """本轮单用户执行完毕后无竞态更新脏集（若执行途中收到新消息则保留并顺延）。"""
    uid_key = str(int(user_id))
    next_ts: float | None = None
    if failed:
        next_ts = now.timestamp()
    else:
        next_ts = _compute_next_dirty_ready_ts(user_id, now)

    with _STATE_LOCK:
        state = _load_lifecycle_state()
        users = state["users"]
        if _dirty_epoch.get(user_id, 0) != epoch_before:
            # 整理期间有新消息到达，确保不丢失唤醒
            fresh_ready = now.timestamp() + max(1, settings.memory_idle_minutes) * 60.0
            users[uid_key] = min(next_ts, fresh_ready) if next_ts is not None else fresh_ready
        elif next_ts is not None:
            users[uid_key] = next_ts
        else:
            users.pop(uid_key, None)
        _save_lifecycle_state(state)

STAGE1_SYSTEM = """你是悦动 AI 运动教练的后台记忆提取员（Stage 1）。
请阅读用户一段已经结束的对话，只提炼“后端业务数据库查不到、但未来多轮对话有价值”的稳定信息。

四类允许提取的笔记（必须是用户本人的情况，帮亲友/父母问的一律忽略！）：
- profile：作息习惯、运动喜好、回答风格偏好（不含身高体重/体能基础、长期可用器械与伤病红线）
- feedback：用户纠正或否定过的排课/建议习惯（必须写清 why 原话原因 和 how_to_apply 适用边界）
- goal：带期限的阶段运动目标
- episode：近期体感反馈或临时日程（如跑完小腿紧、本周出差没带器械，带 expires YYYY-MM-DD）

严格排除清单（绝对禁止提取）：
- 积分、排名、连签天数、运动打卡记录与时长、优惠券、订单、商品价格库存
- 一次性任务或普通科普、密码/Token/手机号/邮箱/身份证
- 非用户本人（帮父母/朋友/同事问的）
- 对话中已标注「[system_notice] 本轮已即时处理记忆」的内容（快通道已当场记入或淡出，严禁重复提取）
- 「用户近期主动撤销/删除清单」中的主题（用户刚明确拒绝过，严禁再次提取）

如果用户提到了本人新的伤病、疼痛禁忌、旧伤康复，或与已有健康档案不同的基础体能画像、长期可用器械增删，放进 health_signals（不要放进 candidates，绝不直接改健康档案）。
只输出严格 JSON：
{
  "candidates": [
    {"type":"profile|feedback|goal|episode","title":"不超过20字","hook":"一句钩子","body":"详细内容","why":"用户原话或触发原因","how_to_apply":"下次怎么套用","expires":null}
  ],
  "health_signals": [
    {"kind":"add|update|resolve","part":"部位(纯条件/器械变更可留空)","description":"情况描述","forbidden_actions":[],"safe_alternatives":[],"basic_info":"","equipment":[],"remove_equipment":[]}
  ],
  "session_summary": "不超过60字的本次对话主题与进展简述"
}
没有新信息时 candidates 和 health_signals 输出空数组。"""

STAGE2_SYSTEM = """你是悦动 AI 运动教练的记忆整合员（Stage 2）。
你会看到该用户当前的 MEMORY.md 目录页、可能相关的已有手记完整正文、近期被用户撤销/删除清单，以及新提取的候选条目 candidates。
请做增量去重与整合，输出要执行的操作列表 ops：
- add：真正新增且与目录、相关完整正文均不重复的条目（严禁重新 add 近期被用户撤销/删除的主题）；
- update：补充或修正已有 slug（含相关完整正文中的长尾条目），必须保留原文中仍有效的旧细节，仅做增量补充或修正，严禁丢失未过时信息；
- retire：某条旧 slug 已被新事实取代。
如果候选都已存在、属于已撤销主题或毫无长期价值，输出 {"ops":[]}。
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
    from ..engine.orchestrator import _default_llm_client

    client = _default_llm_client()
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


def _clean_signal_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x or "").strip()]


def _has_health_signal_content(sig: Any) -> bool:
    if not isinstance(sig, dict):
        return False
    return bool(
        str(sig.get("part") or "").strip()
        or str(sig.get("description") or "").strip()
        or str(sig.get("basic_info") or sig.get("basicInfo") or "").strip()
        or _clean_signal_list(sig.get("forbidden_actions") or sig.get("forbiddenActions"))
        or _clean_signal_list(sig.get("safe_alternatives") or sig.get("safeAlternatives"))
        or _clean_signal_list(sig.get("equipment"))
        or _clean_signal_list(sig.get("remove_equipment") or sig.get("removeEquipment"))
    )


def _is_noop_health_signal(sig: dict[str, Any], health: Any) -> bool:
    """若信号仅涉及基础画像/器械且相对当前 HEALTH.md 无任何净变化，跳过冗余提案。"""
    has_condition_fields = bool(
        str(sig.get("part") or "").strip()
        or str(sig.get("description") or "").strip()
        or _clean_signal_list(sig.get("forbidden_actions") or sig.get("forbiddenActions"))
        or _clean_signal_list(sig.get("safe_alternatives") or sig.get("safeAlternatives"))
    )
    if has_condition_fields:
        return False

    new_basic = str(sig.get("basic_info") or sig.get("basicInfo") or "").strip()
    basic_changed = bool(new_basic) and new_basic != (health.basic_info or "").strip()

    cur_eq = {e.strip().lower() for e in (health.equipment or []) if e and e.strip()}
    add_eq = _clean_signal_list(sig.get("equipment"))
    rem_eq = _clean_signal_list(sig.get("remove_equipment") or sig.get("removeEquipment"))
    add_changed = any(e.lower() not in cur_eq for e in add_eq)
    rem_changed = any(e.lower() in cur_eq for e in rem_eq)
    return not (basic_changed or add_changed or rem_changed)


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


def _format_rejected_block(rejected: list[dict[str, Any]]) -> str:
    if not rejected:
        return ""
    lines = ["用户近期主动撤销/删除的记忆清单（严禁再次提取或重新 add）："]
    for item in rejected[-20:]:
        title = str(item.get("title") or item.get("slug") or "").strip()
        hook = str(item.get("hook") or "").strip()
        slug = str(item.get("slug") or "").strip()
        hook_part = f" — {hook}" if hook else ""
        lines.append(f"- [{slug}] {title}{hook_part}")
    return "\n".join(lines)


def _collect_related_notes_block(
    user_id: int,
    candidates: list[dict[str, Any]],
    *,
    max_notes: int = 5,
) -> str:
    """按候选内容检索最相关的已有手记完整正文（含长尾），避免 Stage 2 update 盲写覆盖丢细节。"""
    picked: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        query = " ".join(
            part
            for part in (
                str(cand.get("title") or "").strip(),
                str(cand.get("hook") or "").strip(),
                str(cand.get("body") or "").strip()[:60],
            )
            if part
        )
        if not query:
            continue
        for hit in search_notes(user_id, query, include_retired=False, limit=3):
            slug = str(hit.get("slug") or "").strip()
            if slug and slug not in picked:
                picked[slug] = hit
                if len(picked) >= max_notes:
                    break
        if len(picked) >= max_notes:
            break

    if not picked:
        return ""

    blocks: list[str] = ["可能相关的已有手记完整正文（update 时必须保留仍有效的原有细节，严禁盲目覆盖丢失）："]
    for slug, note in picked.items():
        lines = [
            f"### [{slug}] ({note.get('type')}) {note.get('title')}",
            f"- hook: {note.get('hook') or ''}",
            f"- body: {str(note.get('body') or '')[:600]}",
        ]
        if note.get("why"):
            lines.append(f"- why: {note.get('why')}")
        if note.get("howToApply"):
            lines.append(f"- how_to_apply: {note.get('howToApply')}")
        if note.get("expires"):
            lines.append(f"- expires: {note.get('expires')}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _mark_stage1_failure(user_id: int, files: list[Path], reason: str) -> None:
    """记录 Stage 2 瞬时失败重试次数；连续失败超限后移入 _stage1_failed/ 隔离毒丸防止无限重试。"""
    for f in files:
        if not f.exists():
            continue
        payload = read_json(f, {})
        if not isinstance(payload, dict):
            payload = {"rawCorrupted": True}
        attempts = int(payload.get("stage2Attempts") or 0) + 1
        payload["stage2Attempts"] = attempts
        payload["lastError"] = str(reason or "unknown")[:200]
        payload["lastFailedAt"] = utcnow_iso()
        if attempts >= MAX_STAGE2_ATTEMPTS:
            failed_path = safe_join(user_id, "_stage1_failed", f.name)
            atomic_write_json(failed_path, payload)
            f.unlink(missing_ok=True)
            logger.warning(
                "Stage2 连续失败 %s 次，已隔离毒丸文件 user=%s file=%s reason=%s",
                attempts,
                user_id,
                f.name,
                payload["lastError"],
            )
        else:
            atomic_write_json(f, payload)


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
        for notice in (m.get("notices") or []):
            if isinstance(notice, dict) and notice.get("kind") in ("memory_saved", "memory_forgotten"):
                ntext = str(notice.get("text") or "").strip()
                if ntext:
                    transcript_lines.append(f"[{m.get('seq')}][system_notice] 本轮已即时处理记忆：{ntext}")
    if not transcript_lines:
        return None

    health = read_health(user_id)
    rejected_block = _format_rejected_block(get_recent_rejected_notes(user_id))
    prompt_parts = [f"已有健康档案摘要：\n{health.raw_markdown[:800] or '（空）'}"]
    if rejected_block:
        prompt_parts.append(rejected_block)
    prompt_parts.append("本次待提取对话：\n" + "\n".join(transcript_lines))
    prompt = "\n\n".join(prompt_parts)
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

    # 健康与条件信号绝不直接改 HEALTH.md，仅写入待确认提案（无净变化则跳过）
    for sig in (data.get("health_signals") or [])[:3]:
        if _has_health_signal_content(sig) and not _is_noop_health_signal(sig, health):
            await add_proposal(user_id, sig, source=f"stage1:{conv_id}")

    candidates = [c for c in (data.get("candidates") or []) if isinstance(c, dict)]
    if candidates:
        atomic_write_json(stage1_path, {"conversationId": conv_id, "until": max_seq, "candidates": candidates})
        mark_user_dirty(user_id, ready_at=0.0, bump_epoch=False)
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

    today_str = utcnow().strftime("%Y-%m-%d")
    daily_limit = max(1, int(settings.memory_daily_max_extractions_per_user))
    if get_daily_consolidate_count(user_id, today_str) >= daily_limit:
        logger.info("后台记忆 Stage2 达到当日配额上限 user=%s limit=%s", user_id, daily_limit)
        return 0

    valid_files: list[Path] = []
    all_candidates: list[dict[str, Any]] = []
    for f in files:
        payload = read_json(f, {})
        if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
            _mark_stage1_failure(user_id, [f], "invalid_stage1_payload")
            continue
        valid_files.append(f)
        for c in payload.get("candidates") or []:
            if isinstance(c, dict):
                all_candidates.append(c)

    if not valid_files:
        return 0

    if not all_candidates:
        for f in valid_files:
            f.unlink(missing_ok=True)
        return 0

    rev_before = get_notes_revision(user_id)
    current_index = read_index(user_id)
    related_block = _collect_related_notes_block(user_id, all_candidates)
    rejected = get_recent_rejected_notes(user_id)
    rejected_block = _format_rejected_block(rejected)

    prompt_parts = [f"当前目录页 MEMORY.md：\n{current_index}"]
    if related_block:
        prompt_parts.append(related_block)
    if rejected_block:
        prompt_parts.append(rejected_block)
    prompt_parts.append(
        f"新提取的候选记忆：\n{json.dumps(all_candidates, ensure_ascii=False, indent=2)}"
    )
    prompt = "\n\n".join(prompt_parts)

    try:
        result = await llm_caller(STAGE2_SYSTEM, prompt, 1200)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Stage2 LLM 调用失败 user=%s err=%s", user_id, exc)
        _mark_stage1_failure(user_id, valid_files, f"llm_error: {exc}")
        return 0
    finally:
        await increment_daily_consolidate_count(user_id, today_str)

    ops = result.get("ops") if isinstance(result, dict) else None
    if not isinstance(ops, list) or not all(
        isinstance(op, dict) and op.get("op") in {"add", "update", "retire"} for op in ops
    ):
        _mark_stage1_failure(user_id, valid_files, "invalid_ops_schema")
        return 0

    # 乐观并发控制：若 Stage 2 调 LLM 期间用户通过快通道或前端抽屉修改了手记，放弃本轮陈旧合并
    expected_rev = rev_before
    if get_notes_revision(user_id) != expected_rev:
        logger.info(
            "Stage2 检测到并发手记修改（revision %s -> %s），放弃陈旧合并等待下轮重试 user=%s",
            expected_rev,
            get_notes_revision(user_id),
            user_id,
        )
        return 0

    rejected_slugs = {str(r.get("slug") or "").strip().lower() for r in rejected if r.get("slug")}
    rejected_titles = {str(r.get("title") or "").strip().lower() for r in rejected if r.get("title")}

    applied = 0
    try:
        for op in ops:
            if get_notes_revision(user_id) != expected_rev:
                logger.info("Stage2 落盘途中检测到外部修改，停止应用剩余陈旧操作 user=%s", user_id)
                return applied

            action = str(op.get("op") or "").lower()
            if action == "retire":
                slug = str(op.get("slug") or "").strip()
                if not slug:
                    continue
                if await retire_note(user_id, slug, record_rejection=False):
                    applied += 1
                    expected_rev = get_notes_revision(user_id)
                else:
                    logger.info("Stage2 跳过不存在的 retire slug user=%s slug=%s", user_id, slug)
            elif action in ("add", "update"):
                note_type = str(op.get("type") or "profile").lower()
                if note_type not in ALLOWED_NOTE_TYPES:
                    logger.info("Stage2 跳过非法笔记类型 user=%s type=%s", user_id, note_type)
                    continue
                title = str(op.get("title") or "").strip()
                body = str(op.get("body") or "").strip()
                why = str(op.get("why") or "").strip()
                how = str(op.get("how_to_apply") or "").strip()
                raw_slug = str(op.get("slug") or "").strip() or None
                err = validate_note_content(note_type, title, body, why, how)
                if err:
                    logger.info("Stage2 跳过违规候选 user=%s reason=%s", user_id, err)
                    continue
                if action == "add":
                    candidate_slug = make_slug(note_type, title, raw_slug)
                    if (
                        candidate_slug in rejected_slugs
                        or (raw_slug and raw_slug.lower() in rejected_slugs)
                        or title.lower() in rejected_titles
                    ):
                        logger.info(
                            "Stage2 拦截近期已撤销/删除记忆复活 user=%s slug=%s title=%s",
                            user_id,
                            candidate_slug,
                            title,
                        )
                        continue
                await save_note(
                    user_id,
                    note_type=note_type,
                    title=title,
                    hook=str(op.get("hook") or "").strip(),
                    body=body,
                    why=why,
                    how_to_apply=how,
                    slug=raw_slug,
                    expires=str(op.get("expires") or "").strip() or None,
                    clear_rejection=False,
                )
                applied += 1
                expected_rev = get_notes_revision(user_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Stage2 落盘异常 user=%s", user_id)
        _mark_stage1_failure(user_id, valid_files, f"apply_error: {exc}")
        return applied

    # 确定性跳过（Hook 2 拦截 / 不存在的 slug / 已撤销拦截）均视为已消费，正常清理 _stage1 防止死循环
    for f in valid_files:
        f.unlink(missing_ok=True)
    return applied


async def _run_user_lifecycle_pass(
    user_id: int,
    now: datetime,
    *,
    llm_caller=_call_json_llm,
) -> tuple[int, int, int]:
    """单用户串行执行：闲置会话 Stage 1 提取 → 用户级 Stage 2 增量整合 → 过期/冷门淡出。"""
    extracted = 0
    convs = list_conversations(user_id, limit=50)
    for conv in convs:
        if _is_conversation_eligible(user_id, conv, now):
            res = await extract_session_stage1(user_id, conv["id"], llm_caller=llm_caller)
            if res is not None:
                extracted += 1
    consolidated = await consolidate_user_stage2(user_id, llm_caller=llm_caller)
    retired = len(await retire_stale_notes(user_id))
    return extracted, consolidated, retired


async def run_lifecycle_pass(
    *,
    max_concurrency: int | None = None,
    user_timeout: float | None = None,
    llm_caller=_call_json_llm,
    now: datetime | None = None,
) -> dict[str, int]:
    """增量脏集巡检：仅处理已到闲置触发时间的活跃用户（O(活跃脏用户数)），不再全量扫盘。"""
    users_dir = settings.data_path / "users"
    if not users_dir.exists():
        return {"scannedUsers": 0, "extracted": 0, "consolidated": 0, "retired": 0}

    ref_now = now or utcnow()
    ref_ts = ref_now.timestamp()
    state = _bootstrap_dirty_users_if_needed(ref_now)
    ready_user_ids = sorted(
        int(uid_str)
        for uid_str, ready_ts in state["users"].items()
        if float(ready_ts) <= ref_ts and (users_dir / uid_str).is_dir()
    )
    if not ready_user_ids:
        return {"scannedUsers": 0, "extracted": 0, "consolidated": 0, "retired": 0}

    concurrency = max(1, int(max_concurrency or settings.memory_worker_max_concurrency))
    timeout_sec = max(
        0.01,
        float(user_timeout if user_timeout is not None else settings.memory_user_pass_timeout_seconds),
    )
    sem = asyncio.Semaphore(concurrency)

    async def _guarded_user_pass(uid: int) -> tuple[int, int, int]:
        async with sem:
            epoch_before = _dirty_epoch.get(uid, 0)
            failed = False
            cancelled = False
            try:
                return await asyncio.wait_for(
                    _run_user_lifecycle_pass(uid, ref_now, llm_caller=llm_caller),
                    timeout=timeout_sec,
                )
            except asyncio.TimeoutError:
                failed = True
                logger.warning("后台记忆巡检单用户超时熔断 user=%s timeout=%ss", uid, timeout_sec)
                return (0, 0, 0)
            except asyncio.CancelledError:
                cancelled = True
                raise
            except Exception:
                failed = True
                logger.exception("后台记忆生命周期巡检异常 user=%s", uid)
                return (0, 0, 0)
            finally:
                if not cancelled:
                    _finalize_dirty_user(uid, epoch_before=epoch_before, now=ref_now, failed=failed)

    results = await asyncio.gather(*(_guarded_user_pass(uid) for uid in ready_user_ids))
    return {
        "scannedUsers": len(ready_user_ids),
        "extracted": sum(r[0] for r in results),
        "consolidated": sum(r[1] for r in results),
        "retired": sum(r[2] for r in results),
    }


async def run_daily_stale_sweep(
    *,
    batch_size: int = 100,
    pause_seconds: float = 0.05,
    now: datetime | None = None,
) -> dict[str, int]:
    """每日低峰分批冷扫：为长期未上线沉默用户清理过期与超 45 天冷门笔记，批次间主动让出事件循环。"""
    users_dir = settings.data_path / "users"
    ref_now = now or utcnow()
    if not users_dir.exists():
        return {"scannedUsers": 0, "retired": 0}

    user_ids = [
        int(entry.name)
        for entry in sorted(users_dir.iterdir())
        if entry.is_dir() and entry.name.isdigit()
    ]
    step = max(1, int(batch_size))
    scanned = 0
    retired = 0
    for start in range(0, len(user_ids), step):
        batch = user_ids[start : start + step]
        for uid in batch:
            notes_dir = users_dir / str(uid) / "notes"
            if not notes_dir.exists() or not any(notes_dir.glob("*.md")):
                continue
            scanned += 1
            try:
                retired += len(await retire_stale_notes(uid))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("每日冷门记忆淡出扫描异常 user=%s", uid)
        if start + step < len(user_ids) and pause_seconds > 0:
            await asyncio.sleep(pause_seconds)

    with _STATE_LOCK:
        state = _load_lifecycle_state()
        state["lastStaleSweepAt"] = ref_now.isoformat().replace("+00:00", "Z")
        _save_lifecycle_state(state)
    return {"scannedUsers": scanned, "retired": retired}


def _is_stale_sweep_due(now: datetime) -> bool:
    interval = max(300, int(settings.memory_stale_sweep_interval_seconds))
    with _STATE_LOCK:
        state = _load_lifecycle_state()
    last_dt = _parse_iso(state.get("lastStaleSweepAt"))
    if last_dt is None:
        return True
    return (now - last_dt).total_seconds() >= interval


async def lifecycle_worker_loop() -> None:
    """随 FastAPI lifespan 启动的轻量后台协程：高频增量脏集巡检 + 每日低峰冷扫。"""
    interval = max(30, settings.memory_scan_interval_seconds)
    logger.info("coach memory lifecycle worker started (interval=%ss)", interval)
    while True:
        await asyncio.sleep(interval)
        try:
            now = utcnow()
            stats = await run_lifecycle_pass(now=now)
            if stats.get("extracted") or stats.get("consolidated") or stats.get("retired"):
                logger.info("memory lifecycle pass stats=%s", stats)
            if _is_stale_sweep_due(now):
                sweep_stats = await run_daily_stale_sweep(now=now)
                if sweep_stats.get("retired"):
                    logger.info("memory daily stale sweep stats=%s", sweep_stats)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("memory lifecycle worker error")
