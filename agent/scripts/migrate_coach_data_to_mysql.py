"""一次性幂等老数据迁移脚本：将 agent/coach_data/users/{uid}/ 导入 MySQL 8 `yuedong_coach`。

支持特性：
- 100% 幂等：重复执行两次所有表行数完全一致，无重复插入；
- 全量覆盖：HEALTH.md、health_proposals.json、PLAN.md、notes/*.md + retired/*.md、_meta.json（含 revision / summaries / rejectedNotes / watermarks / usage）、_stage1/*.json、_stage1_failed/*.json、conversations/index.json + *.jsonl + *.feedback.json、_tickets.json；
- 所有空字符串 client_message_id 强转 NULL；coach_message_extra 仅非空写入；全部时间统一按 UTC 写入 DATETIME(3)。

用法：
    python scripts/migrate_coach_data_to_mysql.py --dry-run
    python scripts/migrate_coach_data_to_mysql.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AGENT_DIR = Path(__file__).resolve().parents[1]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from app.config import settings
from app.db.engine import close_db, parse_utc_date, parse_utc_dt, session_scope
from app.db.models import (
    CoachActionTicket,
    CoachConversation,
    CoachHealth,
    CoachHealthProposal,
    CoachMessage,
    CoachMessageExtra,
    CoachNote,
    CoachPlan,
    CoachRejectedNote,
    CoachStage1Failed,
    CoachStage1Pending,
    CoachUserMeta,
)
from app.workspace.models import ALLOWED_NOTE_TYPES
from app.workspace.sandbox import parse_frontmatter, utcnow_naive


def _read_json_safe(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _clean_str_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    out: list[str] = []
    for v in values:
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def _ts_or_now(value: Any, fallback: datetime | None = None) -> datetime:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(tzinfo=None)
    parsed = parse_utc_dt(value)
    if parsed is not None:
        return parsed
    return fallback or utcnow_naive()


def _legacy_plan_notes(body: str, count: int) -> str:
    lines = body.splitlines()
    if not lines or not lines[0].startswith("# "):
        return body.strip()
    start = 1
    if len(lines) > start and lines[start].startswith("周期目标："):
        start += 1
    if len(lines) > start and not lines[start]:
        start += 1
    return "\n".join(lines[start + count :]).strip()


async def migrate_directory(data_dir: Path, *, dry_run: bool = False) -> dict[str, int]:
    """扫描 data_dir/users/{uid}/ 并幂等导入 yuedong_coach，返回各表迁移条数统计。"""
    counts: dict[str, int] = {
        "users": 0,
        "coach_health": 0,
        "coach_health_proposal": 0,
        "coach_plan": 0,
        "coach_note": 0,
        "coach_user_meta": 0,
        "coach_rejected_note": 0,
        "coach_stage1_pending": 0,
        "coach_stage1_failed": 0,
        "coach_conversation": 0,
        "coach_message": 0,
        "coach_message_extra": 0,
        "coach_action_ticket": 0,
    }

    users_root = data_dir / "users"
    if not users_root.exists():
        return counts

    user_dirs = [p for p in sorted(users_root.iterdir()) if p.is_dir() and p.name.isdigit()]
    for udir in user_dirs:
        uid = int(udir.name)
        counts["users"] += 1
        meta_json = _read_json_safe(udir / "_meta.json", {})
        if not isinstance(meta_json, dict):
            meta_json = {}
        usage_map = meta_json.get("usage") if isinstance(meta_json.get("usage"), dict) else {}
        watermarks = meta_json.get("watermarks") if isinstance(meta_json.get("watermarks"), dict) else {}

        async with session_scope() as session:
            # 1. HEALTH.md -> coach_health
            health_path = udir / "HEALTH.md"
            if health_path.exists():
                h_meta, _ = parse_frontmatter(health_path.read_text(encoding="utf-8"))
                conditions: list[dict[str, Any]] = []
                for c in h_meta.get("conditions") or []:
                    if not isinstance(c, dict):
                        continue
                    part = str(c.get("part") or "").strip()
                    desc = str(c.get("description") or "").strip()
                    if not part and not desc:
                        continue
                    conditions.append({
                        "part": part or "通用",
                        "description": desc,
                        "forbidden_actions": _clean_str_list(c.get("forbidden_actions")),
                        "safe_alternatives": _clean_str_list(c.get("safe_alternatives")),
                        "confirmed_at": str(c.get("confirmed_at") or ""),
                    })
                counts["coach_health"] += 1
                if not dry_run:
                    stmt = mysql_insert(CoachHealth).values(
                        user_id=uid,
                        basic_info=str(h_meta.get("basic_info") or "").strip()[:500],
                        equipment=_clean_str_list(h_meta.get("equipment")),
                        conditions=conditions,
                        forbidden_actions=_clean_str_list(h_meta.get("forbidden_actions")),
                        safe_alternatives=_clean_str_list(h_meta.get("safe_alternatives")),
                        updated_at=_ts_or_now(h_meta.get("updated_at")),
                    )
                    stmt = stmt.on_duplicate_key_update(
                        basic_info=stmt.inserted.basic_info,
                        equipment=stmt.inserted.equipment,
                        conditions=stmt.inserted.conditions,
                        forbidden_actions=stmt.inserted.forbidden_actions,
                        safe_alternatives=stmt.inserted.safe_alternatives,
                        updated_at=stmt.inserted.updated_at,
                    )
                    await session.execute(stmt)

            # 2. health_proposals.json -> coach_health_proposal
            proposals_raw = _read_json_safe(udir / "health_proposals.json", [])
            if isinstance(proposals_raw, list):
                for prop in proposals_raw:
                    if not isinstance(prop, dict):
                        continue
                    pid = str(prop.get("id") or uuid.uuid4().hex[:12])[:32]
                    payload = prop.get("payload") if isinstance(prop.get("payload"), dict) else {}
                    created_dt = _ts_or_now(prop.get("createdAt"))
                    updated_dt = _ts_or_now(prop.get("decidedAt") or prop.get("updatedAt"), fallback=created_dt)
                    counts["coach_health_proposal"] += 1
                    if not dry_run:
                        stmt = mysql_insert(CoachHealthProposal).values(
                            id=pid,
                            user_id=uid,
                            part=str(payload.get("part") or "").strip()[:64],
                            kind=str(payload.get("kind") or "add").strip().lower()[:16] or "add",
                            status=str(prop.get("status") or "pending")[:16],
                            merge_count=int(prop.get("mergeCount") or 1),
                            source=str(prop.get("source") or "background")[:128],
                            payload=payload,
                            created_at=created_dt,
                            updated_at=updated_dt,
                        )
                        stmt = stmt.on_duplicate_key_update(
                            status=stmt.inserted.status,
                            merge_count=stmt.inserted.merge_count,
                            payload=stmt.inserted.payload,
                            updated_at=stmt.inserted.updated_at,
                        )
                        await session.execute(stmt)

            # 3. PLAN.md -> coach_plan
            plan_path = udir / "PLAN.md"
            if plan_path.exists():
                p_meta, p_body = parse_frontmatter(plan_path.read_text(encoding="utf-8"))
                raw_items = p_meta.get("items") if isinstance(p_meta.get("items"), list) else []
                clean_items: list[dict[str, Any]] = []
                for it in raw_items:
                    if not isinstance(it, dict) or not str(it.get("sport") or "").strip():
                        continue
                    entry: dict[str, Any] = {
                        "day": str(it.get("day") or "灵活").strip(),
                        "sport": str(it.get("sport") or "").strip(),
                        "target_min": max(1, int(it.get("target_min") or it.get("targetMin") or 30)),
                    }
                    if it.get("user_sport_id") is not None:
                        entry["user_sport_id"] = int(it["user_sport_id"])
                    if str(it.get("note") or "").strip():
                        entry["note"] = str(it["note"]).strip()
                    clean_items.append(entry)
                notes_val = str(p_meta.get("notes") if "notes" in p_meta else _legacy_plan_notes(p_body, len(clean_items)))
                counts["coach_plan"] += 1
                if not dry_run:
                    stmt = mysql_insert(CoachPlan).values(
                        user_id=uid,
                        week_of=parse_utc_date(p_meta.get("week_of")),
                        title=str(p_meta.get("title") or "").strip()[:120],
                        goal=str(p_meta.get("goal") or "").strip()[:500],
                        notes=notes_val,
                        items=clean_items,
                        updated_at=_ts_or_now(p_meta.get("updated_at")),
                    )
                    stmt = stmt.on_duplicate_key_update(
                        week_of=stmt.inserted.week_of,
                        title=stmt.inserted.title,
                        goal=stmt.inserted.goal,
                        notes=stmt.inserted["notes"],
                        items=stmt.inserted["items"],
                        updated_at=stmt.inserted["updated_at"],
                    )
                    await session.execute(stmt)

            # 4. notes/*.md & retired/*.md -> coach_note
            for folder_name, status in (("notes", "active"), ("retired", "retired")):
                folder = udir / folder_name
                if not folder.exists():
                    continue
                for md_path in sorted(folder.glob("*.md")):
                    n_meta, n_body = parse_frontmatter(md_path.read_text(encoding="utf-8"))
                    slug = str(n_meta.get("slug") or md_path.stem).strip().lower()[:64]
                    note_type = str(n_meta.get("type") or "profile").strip().lower()
                    if note_type not in ALLOWED_NOTE_TYPES:
                        note_type = "profile"
                    usage = usage_map.get(slug) if isinstance(usage_map.get(slug), dict) else {}
                    created_dt = _ts_or_now(n_meta.get("created"))
                    updated_dt = _ts_or_now(n_meta.get("modified"), fallback=created_dt)
                    last_used_dt = parse_utc_dt(usage.get("lastUsedAt"))
                    counts["coach_note"] += 1
                    if not dry_run:
                        stmt = mysql_insert(CoachNote).values(
                            user_id=uid,
                            slug=slug,
                            note_type=note_type,
                            status=status,
                            title=str(n_meta.get("title") or slug).strip()[:64],
                            hook=str(n_meta.get("hook") or "").strip()[:128],
                            body=n_body,
                            why=str(n_meta.get("why") or "").strip()[:500],
                            how_to_apply=str(n_meta.get("how_to_apply") or "").strip()[:500],
                            pinned=1 if bool(n_meta.get("pinned", False)) else 0,
                            used_count=int(usage.get("usedCount") or 0),
                            last_used_at=last_used_dt,
                            expires_at=parse_utc_date(n_meta.get("expires")),
                            created_at=created_dt,
                            updated_at=updated_dt,
                        )
                        stmt = stmt.on_duplicate_key_update(
                            note_type=stmt.inserted.note_type,
                            status=stmt.inserted.status,
                            title=stmt.inserted.title,
                            hook=stmt.inserted.hook,
                            body=stmt.inserted.body,
                            why=stmt.inserted.why,
                            how_to_apply=stmt.inserted.how_to_apply,
                            pinned=stmt.inserted.pinned,
                            used_count=stmt.inserted.used_count,
                            last_used_at=stmt.inserted.last_used_at,
                            expires_at=stmt.inserted.expires_at,
                            updated_at=stmt.inserted.updated_at,
                        )
                        await session.execute(stmt)

            # 5. _meta.json -> coach_user_meta + coach_rejected_note
            if meta_json:
                summaries = meta_json.get("latestSessionSummaries")
                if not isinstance(summaries, list):
                    summaries = []
                counts["coach_user_meta"] += 1
                if not dry_run:
                    stmt = mysql_insert(CoachUserMeta).values(
                        user_id=uid,
                        notes_revision=int(meta_json.get("notesRevision") or 0),
                        latest_session_summaries=summaries[-5:],
                        updated_at=func.utc_timestamp(3),
                    )
                    stmt = stmt.on_duplicate_key_update(
                        notes_revision=stmt.inserted.notes_revision,
                        latest_session_summaries=stmt.inserted.latest_session_summaries,
                        updated_at=func.utc_timestamp(3),
                    )
                    await session.execute(stmt)

                for rej in meta_json.get("rejectedNotes") or []:
                    if not isinstance(rej, dict) or not str(rej.get("slug") or "").strip():
                        continue
                    slug = str(rej["slug"]).strip().lower()[:64]
                    counts["coach_rejected_note"] += 1
                    if not dry_run:
                        stmt = mysql_insert(CoachRejectedNote).values(
                            user_id=uid,
                            slug=slug,
                            title=str(rej.get("title") or slug).strip()[:64],
                            hook=str(rej.get("hook") or "").strip()[:128],
                            reason=str(rej.get("reason") or "user_undo").strip()[:64],
                            rejected_at=_ts_or_now(rej.get("rejectedAt")),
                        )
                        stmt = stmt.on_duplicate_key_update(
                            title=stmt.inserted.title,
                            hook=stmt.inserted.hook,
                            reason=stmt.inserted.reason,
                            rejected_at=stmt.inserted.rejected_at,
                        )
                        await session.execute(stmt)

            # 6. _stage1/*.json -> coach_stage1_pending
            stage1_dir = udir / "_stage1"
            if stage1_dir.exists():
                for sf in sorted(stage1_dir.glob("*.json")):
                    payload = _read_json_safe(sf, {})
                    if not isinstance(payload, dict):
                        continue
                    cid = str(payload.get("conversationId") or sf.stem)[:36]
                    cands = payload.get("candidates") if isinstance(payload.get("candidates"), list) else []
                    counts["coach_stage1_pending"] += 1
                    if not dry_run:
                        stmt = mysql_insert(CoachStage1Pending).values(
                            user_id=uid,
                            conv_id=cid,
                            until_seq=int(payload.get("until") or 0),
                            candidates=cands,
                            attempts=int(payload.get("stage2Attempts") or 0),
                            last_error=str(payload.get("lastError") or "")[:255],
                            updated_at=_ts_or_now(payload.get("lastFailedAt")),
                        )
                        stmt = stmt.on_duplicate_key_update(
                            until_seq=stmt.inserted.until_seq,
                            candidates=stmt.inserted.candidates,
                            attempts=stmt.inserted.attempts,
                            last_error=stmt.inserted.last_error,
                            updated_at=stmt.inserted.updated_at,
                        )
                        await session.execute(stmt)

            # 7. _stage1_failed/*.json -> coach_stage1_failed（幂等去重查重，无唯一键）
            failed_dir = udir / "_stage1_failed"
            if failed_dir.exists():
                for ff in sorted(failed_dir.glob("*.json")):
                    payload = _read_json_safe(ff, {})
                    if not isinstance(payload, dict):
                        continue
                    cid = str(payload.get("conversationId") or ff.stem)[:36]
                    until_seq = int(payload.get("until") or 0)
                    last_err = str(payload.get("lastError") or "")[:255]
                    counts["coach_stage1_failed"] += 1
                    if not dry_run:
                        exists = (
                            await session.execute(
                                select(CoachStage1Failed.id)
                                .where(
                                    CoachStage1Failed.user_id == uid,
                                    CoachStage1Failed.conv_id == cid,
                                    CoachStage1Failed.until_seq == until_seq,
                                    CoachStage1Failed.last_error == last_err,
                                )
                                .limit(1)
                            )
                        ).scalar_one_or_none()
                        if exists is None:
                            await session.execute(
                                mysql_insert(CoachStage1Failed).values(
                                    user_id=uid,
                                    conv_id=cid,
                                    until_seq=until_seq,
                                    candidates=payload.get("candidates") if isinstance(payload.get("candidates"), list) else [],
                                    attempts=int(payload.get("stage2Attempts") or 3),
                                    last_error=last_err,
                                    failed_at=_ts_or_now(payload.get("lastFailedAt")),
                                )
                            )

            # 8. conversations/index.json + *.jsonl + *.feedback.json -> coach_conversation + coach_message (+ extra)
            convs_dir = udir / "conversations"
            conv_index = _read_json_safe(convs_dir / "index.json", [])
            if isinstance(conv_index, list):
                for conv in conv_index:
                    if not isinstance(conv, dict) or not str(conv.get("id") or "").strip():
                        continue
                    cid = str(conv["id"]).strip()[:36]
                    created_dt = _ts_or_now(conv.get("createdAt"))
                    last_msg_dt = _ts_or_now(conv.get("lastMessageAt"), fallback=created_dt)
                    wm = int(watermarks.get(cid) or 0)
                    counts["coach_conversation"] += 1
                    if not dry_run:
                        stmt = mysql_insert(CoachConversation).values(
                            id=cid,
                            user_id=uid,
                            title=str(conv.get("title") or "新对话")[:120],
                            incognito=1 if bool(conv.get("incognito")) else 0,
                            message_count=int(conv.get("messageCount") or 0),
                            last_seq=int(conv.get("lastSeq") or 0),
                            mode_start_seq=int(conv.get("modeStartSeq") or 0),
                            legacy_private_until=int(conv.get("legacyPrivateUntil") or 0),
                            extract_watermark=wm,
                            compact_summary=str(conv.get("compactSummary") or ""),
                            compact_until_seq=int(conv.get("compactUntilSeq") or 0),
                            task_state=conv.get("taskState") if isinstance(conv.get("taskState"), dict) else None,
                            last_message_at=last_msg_dt,
                            created_at=created_dt,
                        )
                        stmt = stmt.on_duplicate_key_update(
                            title=stmt.inserted.title,
                            incognito=stmt.inserted.incognito,
                            message_count=stmt.inserted.message_count,
                            last_seq=stmt.inserted.last_seq,
                            mode_start_seq=stmt.inserted.mode_start_seq,
                            legacy_private_until=stmt.inserted.legacy_private_until,
                            extract_watermark=stmt.inserted.extract_watermark,
                            compact_summary=stmt.inserted.compact_summary,
                            compact_until_seq=stmt.inserted.compact_until_seq,
                            task_state=stmt.inserted.task_state,
                            last_message_at=stmt.inserted.last_message_at,
                        )
                        await session.execute(stmt)

                    fb_map = _read_json_safe(convs_dir / f"{cid}.feedback.json", {})
                    if not isinstance(fb_map, dict):
                        fb_map = {}

                    jsonl_path = convs_dir / f"{cid}.jsonl"
                    if jsonl_path.exists():
                        for raw_line in jsonl_path.read_text(encoding="utf-8").splitlines():
                            if not raw_line.strip():
                                continue
                            try:
                                m = json.loads(raw_line)
                            except ValueError:
                                continue
                            if not isinstance(m, dict):
                                continue
                            seq = int(m.get("seq") or m.get("id") or 0)
                            if seq <= 0:
                                continue
                            raw_cmid = m.get("clientMessageId")
                            cmid = str(raw_cmid).strip()[:64] if (raw_cmid is not None and str(raw_cmid).strip()) else None
                            fb = fb_map.get(str(seq))
                            clean_fb = str(fb) if str(fb) in ("up", "down") else None
                            steps = m.get("steps") if isinstance(m.get("steps"), list) and m.get("steps") else None
                            notices = m.get("notices") if isinstance(m.get("notices"), list) and m.get("notices") else None
                            action_cards = m.get("actionCards") if isinstance(m.get("actionCards"), list) and m.get("actionCards") else None
                            usage_json = m.get("usage") if isinstance(m.get("usage"), dict) and m.get("usage") else None
                            has_extra = bool(steps or notices or action_cards or usage_json)

                            counts["coach_message"] += 1
                            if has_extra:
                                counts["coach_message_extra"] += 1
                            if not dry_run:
                                m_stmt = mysql_insert(CoachMessage).values(
                                    conv_id=cid,
                                    user_id=uid,
                                    seq=seq,
                                    role=str(m.get("role") or "user")[:16],
                                    content=str(m.get("content") or ""),
                                    status=str(m.get("status") or "completed")[:16],
                                    client_message_id=cmid,
                                    incognito=1 if bool(m.get("incognito")) else 0,
                                    elapsed_ms=int(m["elapsedMs"]) if m.get("elapsedMs") is not None else None,
                                    trace_id=str(m["traceId"])[:64] if m.get("traceId") is not None else None,
                                    feedback=clean_fb,
                                    created_at=_ts_or_now(m.get("createdAt"), fallback=created_dt),
                                )
                                m_stmt = m_stmt.on_duplicate_key_update(
                                    content=m_stmt.inserted.content,
                                    status=m_stmt.inserted.status,
                                    elapsed_ms=m_stmt.inserted.elapsed_ms,
                                    trace_id=m_stmt.inserted.trace_id,
                                    feedback=m_stmt.inserted.feedback,
                                )
                                await session.execute(m_stmt)

                                if has_extra:
                                    msg_id = (
                                        await session.execute(
                                            select(CoachMessage.id).where(
                                                CoachMessage.conv_id == cid,
                                                CoachMessage.user_id == uid,
                                                CoachMessage.seq == seq,
                                            )
                                        )
                                    ).scalar_one()
                                    ex_stmt = mysql_insert(CoachMessageExtra).values(
                                        message_id=int(msg_id),
                                        conv_id=cid,
                                        user_id=uid,
                                        steps=steps,
                                        notices=notices,
                                        action_cards=action_cards,
                                        usage_json=usage_json,
                                    )
                                    ex_stmt = ex_stmt.on_duplicate_key_update(
                                        steps=ex_stmt.inserted.steps,
                                        notices=ex_stmt.inserted.notices,
                                        action_cards=ex_stmt.inserted.action_cards,
                                        usage_json=ex_stmt.inserted.usage_json,
                                    )
                                    await session.execute(ex_stmt)

            # 9. _tickets.json -> coach_action_ticket
            tickets_raw = _read_json_safe(udir / "_tickets.json", {})
            if isinstance(tickets_raw, dict):
                for tid_key, t in tickets_raw.items():
                    if not isinstance(t, dict):
                        continue
                    tid = str(t.get("ticketId") or tid_key)[:40]
                    created_dt = _ts_or_now(t.get("createdAt") or t.get("createdTs"))
                    expires_dt = _ts_or_now(t.get("expiresTs"), fallback=created_dt)
                    started_dt = _ts_or_now(t.get("startedTs")) if t.get("startedTs") else None
                    counts["coach_action_ticket"] += 1
                    if not dry_run:
                        t_stmt = mysql_insert(CoachActionTicket).values(
                            ticket_id=tid,
                            user_id=uid,
                            action_type=str(t.get("actionType") or "unknown")[:40],
                            title=str(t.get("title") or "")[:120],
                            summary=str(t.get("summary") or "")[:500],
                            warning=str(t.get("warning") or "")[:500],
                            details=t.get("details") if isinstance(t.get("details"), list) else [],
                            status=str(t.get("status") or "pending")[:16],
                            attempt=str(t["attempt"])[:40] if t.get("attempt") else None,
                            payload=t.get("payload") if isinstance(t.get("payload"), dict) else {},
                            result=t.get("result") if isinstance(t.get("result"), dict) else None,
                            expires_at=expires_dt,
                            started_at=started_dt,
                            created_at=created_dt,
                        )
                        t_stmt = t_stmt.on_duplicate_key_update(
                            status=t_stmt.inserted.status,
                            payload=t_stmt.inserted.payload,
                            result=t_stmt.inserted.result,
                            started_at=t_stmt.inserted.started_at,
                        )
                        await session.execute(t_stmt)

            if dry_run:
                await session.rollback()

    return counts


async def _main() -> None:
    parser = argparse.ArgumentParser(description="将本地 coach_data 幂等迁移至 MySQL 8 yuedong_coach")
    parser.add_argument("--data-dir", default=str(settings.data_path), help="旧 coach_data 目录路径")
    parser.add_argument("--mysql-url", default="", help="覆盖目标 SQLAlchemy MySQL URL")
    parser.add_argument("--dry-run", action="store_true", help="仅预演统计，不写入数据库")
    args = parser.parse_args()

    if args.mysql_url:
        settings.coach_mysql_url = args.mysql_url
    try:
        stats = await migrate_directory(Path(args.data_dir), dry_run=bool(args.dry_run))
        print(json.dumps({"dryRun": bool(args.dry_run), "counts": stats}, ensure_ascii=False, indent=2))
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(_main())
