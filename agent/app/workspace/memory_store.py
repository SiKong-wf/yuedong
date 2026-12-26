"""动态长期记忆存储：coach_note + coach_user_meta + coach_rejected_note（MySQL 8）+ Redis 配额。

设计要点：
1. 四类封闭枚举：profile / feedback / goal / episode；
2. 唯一真相在 coach_note，MEMORY.md 目录页实时按保留分渲染（≤30 行 / ≤2000 字），严禁缓存进 Redis；
3. read_note(track_usage=True) 仅递增 used_count 与 last_used_at，绝不递增 notes_revision；
4. 所有增/改/淡出/恢复/删除/置顶/淘汰在单短事务内同步递增 coach_user_meta.notes_revision；
5. 每日配额（quota:s1 / quota:s2）走 Redis（Fail-Closed）。
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..db.engine import fmt_utc_iso, parse_utc_date, session_scope
from ..db.models import CoachConversation, CoachNote, CoachRejectedNote, CoachUserMeta
from ..db.redis_client import get_daily_quota, incr_daily_quota
from .models import ALLOWED_NOTE_TYPES, NoteEntry
from .sandbox import SandboxViolation, utcnow, utcnow_iso, validate_conv_id, validate_slug, validate_user_id

TYPE_PRIORITY = {"profile": 0, "feedback": 1, "goal": 2, "episode": 3}
_NON_ASCII_SLUG = re.compile(r"[^a-z0-9_-]+")
_MULTI_DASH = re.compile(r"-+")
_FORGET_PREFIX = re.compile(r"^(请|帮我|麻烦)?\s*(忘掉|忘记|别记|不要记|删除|删掉)\s*")


async def ensure_user_meta(session: AsyncSession, user_id: int) -> None:
    """任何读或 CAS 前先 INSERT IGNORE，确保新用户在 coach_user_meta 必有行。"""
    uid = validate_user_id(user_id)
    stmt = (
        mysql_insert(CoachUserMeta)
        .values(
            user_id=uid,
            notes_revision=0,
            latest_session_summaries=[],
            updated_at=func.utc_timestamp(3),
        )
        .prefix_with("IGNORE")
    )
    await session.execute(stmt)


async def lock_user_meta_in_session(session: AsyncSession, user_id: int) -> None:
    """对已存在的 coach_user_meta 主键行加记录锁（绝不产生 InnoDB 间隙锁），用于单用户内写操作串行化。"""
    uid = validate_user_id(user_id)
    await ensure_user_meta(session, uid)
    await session.execute(
        select(CoachUserMeta.user_id)
        .where(CoachUserMeta.user_id == uid)
        .with_for_update()
    )


async def bump_notes_revision_in_session(session: AsyncSession, user_id: int) -> int:
    uid = validate_user_id(user_id)
    await ensure_user_meta(session, uid)
    await session.execute(
        update(CoachUserMeta)
        .where(CoachUserMeta.user_id == uid)
        .values(
            notes_revision=CoachUserMeta.notes_revision + 1,
            updated_at=func.utc_timestamp(3),
        )
    )
    rev = (
        await session.execute(
            select(CoachUserMeta.notes_revision).where(CoachUserMeta.user_id == uid)
        )
    ).scalar_one()
    return int(rev)


async def record_rejected_in_session(
    session: AsyncSession,
    user_id: int,
    *,
    slug: str,
    title: str,
    hook: str = "",
    reason: str = "user_undo",
) -> None:
    uid = validate_user_id(user_id)
    clean_slug = (slug or "").strip().lower()[:64]
    if not clean_slug:
        return
    stmt = mysql_insert(CoachRejectedNote).values(
        user_id=uid,
        slug=clean_slug,
        title=(title or clean_slug).strip()[:64],
        hook=(hook or "").strip()[:128],
        reason=(reason or "user_undo").strip()[:64],
        rejected_at=func.utc_timestamp(3),
    )
    stmt = stmt.on_duplicate_key_update(
        title=stmt.inserted.title,
        hook=stmt.inserted.hook,
        reason=stmt.inserted.reason,
        rejected_at=func.utc_timestamp(3),
    )
    await session.execute(stmt)


async def clear_rejected_in_session(session: AsyncSession, user_id: int, slug: str) -> None:
    uid = validate_user_id(user_id)
    clean_slug = (slug or "").strip().lower()[:64]
    await session.execute(
        delete(CoachRejectedNote).where(
            CoachRejectedNote.user_id == uid,
            CoachRejectedNote.slug == clean_slug,
        )
    )


async def get_notes_revision(user_id: int) -> int:
    """读取用户笔记仓乐观版本号（先 INSERT IGNORE 保证新用户有行）。"""
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        await ensure_user_meta(session, uid)
        rev = (
            await session.execute(
                select(CoachUserMeta.notes_revision).where(CoachUserMeta.user_id == uid)
            )
        ).scalar_one()
        return int(rev or 0)


async def get_recent_rejected_notes(user_id: int, *, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    """返回用户近 N 天主动撤销/淡出/删除的记忆清单，防止后台慢通道复活已拒绝记忆。"""
    uid = validate_user_id(user_id)
    d = max(1, int(days))
    lim = max(1, min(int(limit), 100))
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(CoachRejectedNote)
                .where(
                    CoachRejectedNote.user_id == uid,
                    CoachRejectedNote.rejected_at >= func.date_sub(func.utc_timestamp(3), text(f"INTERVAL {d} DAY")),
                )
                .order_by(CoachRejectedNote.rejected_at.desc())
                .limit(lim)
            )
        ).scalars().all()
        return [
            {
                "slug": r.slug,
                "title": r.title,
                "hook": r.hook,
                "reason": r.reason,
                "rejectedAt": fmt_utc_iso(r.rejected_at),
            }
            for r in rows
        ]


async def cleanup_expired_rejected_notes(*, batch_size: int = 500, retention_days: int = 30) -> int:
    """每日分批清理超 30 天历史拒绝记录。"""
    step = max(10, min(int(batch_size), 2000))
    days = max(1, int(retention_days))
    deleted_total = 0
    while True:
        async with session_scope() as session:
            res = await session.execute(
                text(
                    "DELETE FROM coach_rejected_note "
                    "WHERE rejected_at < DATE_SUB(UTC_TIMESTAMP(3), INTERVAL :days DAY) "
                    "LIMIT :limit_n"
                ),
                {"days": days, "limit_n": step},
            )
            batch_deleted = int(res.rowcount or 0)
        deleted_total += batch_deleted
        if batch_deleted < step:
            break
        await asyncio.sleep(0.02)
    return deleted_total


def _parse_dt(text_val: str | None) -> datetime | None:
    raw = (text_val or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        try:
            return datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def make_slug(note_type: str, title: str, raw_slug: str | None = None) -> str:
    """生成合规且可读的 ASCII slug，避免非 ASCII 或重复碰撞。"""
    prefix = note_type if note_type in ALLOWED_NOTE_TYPES else "note"
    if raw_slug:
        cleaned = _MULTI_DASH.sub("-", _NON_ASCII_SLUG.sub("-", raw_slug.strip().lower())).strip("-_")
        if len(cleaned) >= 2:
            if not cleaned.startswith(prefix + "-"):
                cleaned = f"{prefix}-{cleaned}"
            return validate_slug(cleaned[:48].rstrip("-_"))

    ascii_part = _MULTI_DASH.sub("-", _NON_ASCII_SLUG.sub("-", (title or "").lower())).strip("-_")
    if len(ascii_part) >= 2:
        candidate = f"{prefix}-{ascii_part}"[:48].rstrip("-_")
        return validate_slug(candidate)

    digest = hashlib.sha1(f"{prefix}:{title}".encode("utf-8")).hexdigest()[:10]
    return validate_slug(f"{prefix}-{digest}")


def compute_retention_score(note: NoteEntry, now: datetime | None = None) -> float:
    """基于真实使用证据的保留分：老但常用受保护，长期无人问津平滑衰减。"""
    ref_now = now or utcnow()
    last_dt = _parse_dt(note.last_used_at) or _parse_dt(note.created) or ref_now
    created_dt = _parse_dt(note.created) or ref_now
    days_since_used = max(0.0, (ref_now - last_dt).total_seconds() / 86400.0)
    age_months = max(0.0, (ref_now - created_dt).total_seconds() / (86400.0 * 30.0))

    effective_count = note.used_count if note.used_count > 0 else (1 if days_since_used <= 7 else 0)
    recency_decay = 0.5 ** (days_since_used / 30.0)
    return math.log(effective_count + 1) * recency_decay - 0.08 * age_months


def _row_to_note(row: CoachNote, now: datetime) -> NoteEntry:
    note_type = row.note_type if row.note_type in ALLOWED_NOTE_TYPES else "profile"
    created_iso = fmt_utc_iso(row.created_at)
    entry = NoteEntry(
        slug=row.slug,
        note_type=note_type,
        title=row.title,
        hook=row.hook or "",
        body=row.body or "",
        why=row.why or "",
        how_to_apply=row.how_to_apply or "",
        created=created_iso[:10] if created_iso else "",
        modified=fmt_utc_iso(row.updated_at),
        expires=row.expires_at.isoformat() if row.expires_at else None,
        pinned=bool(row.pinned),
        status=row.status or "active",
        used_count=int(row.used_count or 0),
        last_used_at=fmt_utc_iso(row.last_used_at) or None,
    )
    entry.score = compute_retention_score(entry, now)
    return entry


def _sort_notes(notes: list[NoteEntry]) -> list[NoteEntry]:
    notes.sort(
        key=lambda n: (
            0 if n.status == "active" else 1,
            0 if n.pinned else 1,
            -n.score,
            TYPE_PRIORITY.get(n.note_type, 9),
            n.slug,
        )
    )
    return notes


async def list_notes(user_id: int, *, include_retired: bool = False) -> list[NoteEntry]:
    """直读 coach_note 列出用户活跃（及可选已淡出）手记，按置顶 + 保留分倒序排列。"""
    uid = validate_user_id(user_id)
    now = utcnow()
    async with session_scope() as session:
        stmt = select(CoachNote).where(CoachNote.user_id == uid)
        if not include_retired:
            stmt = stmt.where(CoachNote.status == "active")
        rows = (await session.execute(stmt)).scalars().all()
    entries = [_row_to_note(r, now) for r in rows]
    return _sort_notes(entries)


def render_index_from_notes(active: list[NoteEntry]) -> str:
    """从活跃手记列表实时渲染兼容旧 MEMORY.md 的目录页（≤30 行 / ≤2000 字）。"""
    ordered = list(active)
    ordered.sort(
        key=lambda n: (
            0 if n.pinned else 1,
            TYPE_PRIORITY.get(n.note_type, 9) if n.used_count == 0 else 1,
            -n.score,
            n.slug,
        )
    )

    max_lines = max(5, settings.memory_index_max_lines)
    max_chars = max(500, settings.memory_index_max_chars)
    header = "# 教练手记目录（需要详情时调用 read_note）"
    lines = [header]
    total_chars = len(header)

    for note in ordered[:max_lines]:
        pin_mark = "★" if note.pinned else ""
        exp_mark = f" (至{note.expires[:10]})" if note.expires else ""
        hook_part = f" — {note.hook[:45]}" if note.hook else ""
        line = f"- [{note.slug}] {pin_mark}{note.title[:28]}{hook_part}{exp_mark}"
        if total_chars + len(line) + 1 > max_chars:
            break
        lines.append(line)
        total_chars += len(line) + 1

    if len(lines) == 1:
        lines.append("（暂无手记）")
    elif len(ordered) > len(lines) - 1:
        hidden = len(ordered) - (len(lines) - 1)
        lines.append(f"（另有 {hidden} 条较冷门手记未展示，可用 search_notes 检索）")

    return "\n".join(lines).strip()


async def read_index(user_id: int) -> str:
    """直读 coach_note 实时渲染手记目录页（绝不走 Redis 缓存）。"""
    active = await list_notes(user_id, include_retired=False)
    return render_index_from_notes(active)


async def save_note_in_session(
    session: AsyncSession,
    user_id: int,
    *,
    note_type: str,
    title: str,
    body: str,
    hook: str = "",
    why: str = "",
    how_to_apply: str = "",
    slug: str | None = None,
    expires: str | None = None,
    pinned: bool = False,
    clear_rejection: bool = True,
    bump_revision: bool = True,
) -> NoteEntry:
    """在指定事务内新增或更新单条手记（供 save_note 与 Stage 2 原子 CAS 复用）。"""
    uid = validate_user_id(user_id)
    clean_type = (note_type or "").strip().lower()
    if clean_type not in ALLOWED_NOTE_TYPES:
        raise ValueError(f"不支持的笔记类型：{note_type}，仅允许 {ALLOWED_NOTE_TYPES}")

    clean_title = (title or "").strip()[:40]
    clean_body = (body or "").strip()[:1200]
    clean_hook = (hook or clean_body[:36]).strip().replace("\n", " ")[:50]
    clean_why = (why or "").strip()[:300]
    clean_how = (how_to_apply or "").strip()[:300]
    if not clean_title or not clean_body:
        raise ValueError("笔记标题与正文不能为空")

    clean_expires_str = (expires or "").strip() or None
    if clean_type == "episode" and not clean_expires_str:
        clean_expires_str = (utcnow() + timedelta(days=14)).strftime("%Y-%m-%d")
    expires_date = parse_utc_date(clean_expires_str)

    resolved_slug = make_slug(clean_type, clean_title, slug)
    if bump_revision:
        await lock_user_meta_in_session(session, uid)

    # 单语句原子 INSERT ... ON DUPLICATE KEY UPDATE，彻底避免缺失行 SELECT ... FOR UPDATE 触发 InnoDB 间隙锁死锁
    stmt = mysql_insert(CoachNote).values(
        user_id=uid,
        slug=resolved_slug,
        note_type=clean_type,
        status="active",
        title=clean_title,
        hook=clean_hook,
        body=clean_body,
        why=clean_why,
        how_to_apply=clean_how,
        pinned=1 if pinned else 0,
        used_count=0,
        last_used_at=None,
        expires_at=expires_date,
        created_at=func.utc_timestamp(3),
        updated_at=func.utc_timestamp(3),
    )
    stmt = stmt.on_duplicate_key_update(
        note_type=stmt.inserted["note_type"],
        status="active",
        title=stmt.inserted["title"],
        hook=stmt.inserted["hook"],
        body=stmt.inserted["body"],
        why=stmt.inserted["why"],
        how_to_apply=stmt.inserted["how_to_apply"],
        pinned=func.greatest(CoachNote.pinned, stmt.inserted["pinned"]),
        expires_at=stmt.inserted["expires_at"],
        updated_at=func.utc_timestamp(3),
    )
    await session.execute(stmt)
    row = (
        await session.execute(
            select(CoachNote).where(CoachNote.user_id == uid, CoachNote.slug == resolved_slug)
        )
    ).scalar_one()

    if clear_rejection:
        await clear_rejected_in_session(session, uid, resolved_slug)
    if bump_revision:
        await bump_notes_revision_in_session(session, uid)

    return _row_to_note(row, utcnow())


async def save_note(
    user_id: int,
    *,
    note_type: str,
    title: str,
    body: str,
    hook: str = "",
    why: str = "",
    how_to_apply: str = "",
    slug: str | None = None,
    expires: str | None = None,
    pinned: bool = False,
    clear_rejection: bool = True,
) -> NoteEntry:
    """新增或更新一条手记并原子递增 notes_revision。"""
    async with session_scope() as session:
        return await save_note_in_session(
            session,
            user_id,
            note_type=note_type,
            title=title,
            body=body,
            hook=hook,
            why=why,
            how_to_apply=how_to_apply,
            slug=slug,
            expires=expires,
            pinned=pinned,
            clear_rejection=clear_rejection,
            bump_revision=True,
        )


async def read_note(user_id: int, slug: str, *, track_usage: bool = True) -> NoteEntry | None:
    """按 slug 精读单篇手记正文；track_usage=True 仅累加 used_count/last_used_at，绝不递增 notes_revision。"""
    uid = validate_user_id(user_id)
    clean_slug = validate_slug(slug)
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachNote).where(CoachNote.user_id == uid, CoachNote.slug == clean_slug)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        if track_usage:
            await session.execute(
                update(CoachNote)
                .where(CoachNote.user_id == uid, CoachNote.slug == clean_slug)
                .values(
                    used_count=CoachNote.used_count + 1,
                    last_used_at=func.utc_timestamp(3),
                )
            )
            await session.refresh(row)
        return _row_to_note(row, utcnow())


async def search_notes(user_id: int, query: str, *, include_retired: bool = True, limit: int = 8) -> list[dict[str, Any]]:
    """基于 jieba+单字字段加权 BM25 检索用户全部手记（覆盖活跃与已淡出）。"""
    q = _FORGET_PREFIX.sub("", (query or "").strip()).strip()
    if not q:
        return []
    notes = await list_notes(user_id, include_retired=include_retired)
    if not notes:
        return []

    from collections import Counter
    from ..rag.retriever import query_content_words, tokenize_lexical

    q_lower = q.lower()
    q_tokens = tokenize_lexical(q)
    q_tf = Counter(q_tokens)
    q_words = query_content_words(q)

    doc_tfs: list[Counter[str]] = []
    doc_lens: list[int] = []
    df: Counter[str] = Counter()
    for note in notes:
        tf: Counter[str] = Counter()
        for tok in tokenize_lexical(f"{note.slug} {note.title} {note.hook}"):
            tf[tok] += 2
        for tok in tokenize_lexical(f"{note.body} {note.why} {note.how_to_apply}"):
            tf[tok] += 1
        doc_tfs.append(tf)
        doc_lens.append(max(1, sum(tf.values())))
        for tok in tf:
            df[tok] += 1

    n_docs = len(notes)
    avgdl = sum(doc_lens) / max(1, n_docs)
    idf = {
        tok: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
        for tok, freq in df.items()
    }

    k1, b = 1.5, 0.75
    scored: list[tuple[float, float, NoteEntry]] = []
    for idx, note in enumerate(notes):
        haystack = f"{note.slug} {note.title} {note.hook} {note.body} {note.why} {note.how_to_apply}".lower()
        exact_hit = q_lower == note.slug or q_lower == note.title.lower()
        substr_hit = q_lower in haystack

        bm25 = 0.0
        dtf = doc_tfs[idx]
        dl = doc_lens[idx]
        matched_toks = 0
        for tok, q_cnt in q_tf.items():
            tf_val = dtf.get(tok, 0)
            if tf_val <= 0:
                continue
            matched_toks += 1
            denom = tf_val + k1 * (1.0 - b + b * dl / avgdl)
            bm25 += idf.get(tok, 0.0) * (tf_val * (k1 + 1.0) / denom) * (1.0 + 0.15 * min(q_cnt - 1, 2))

        if q_words:
            total_w = sum(len(w) for w in q_words)
            matched_w = sum(len(w) for w in q_words if w in haystack)
            cov = matched_w / total_w if total_w else 0.0
        else:
            cov = 1.0 if substr_hit else 0.0

        bm25_sat = bm25 / (bm25 + 4.0) if bm25 > 0 else 0.0
        if exact_hit:
            match_score = 1.5
        elif substr_hit:
            match_score = max(0.75, 0.55 * cov + 0.45 * bm25_sat)
        elif matched_toks > 0:
            match_score = 0.55 * cov + 0.45 * bm25_sat
        else:
            match_score = 0.0

        if match_score >= 0.22:
            scored.append((match_score, bm25, note))

    scored.sort(key=lambda item: (item[0], item[1], item[2].score), reverse=True)
    return [
        {**note.to_dict(), "matchScore": round(min(1.0, score), 3)}
        for score, _, note in scored[: max(1, min(limit, 20))]
    ]


async def retire_note_in_session(
    session: AsyncSession,
    user_id: int,
    slug: str,
    *,
    record_rejection: bool = False,
    reason: str = "user_retire",
    bump_revision: bool = True,
) -> bool:
    uid = validate_user_id(user_id)
    clean_slug = validate_slug(slug)
    if bump_revision:
        await lock_user_meta_in_session(session, uid)
    row = (
        await session.execute(
            select(CoachNote).where(
                CoachNote.user_id == uid,
                CoachNote.slug == clean_slug,
                CoachNote.status == "active",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False

    row.status = "retired"
    row.updated_at = func.utc_timestamp(3)
    if record_rejection:
        await record_rejected_in_session(
            session,
            uid,
            slug=clean_slug,
            title=row.title or clean_slug,
            hook=row.hook or "",
            reason=reason,
        )
    if bump_revision:
        await bump_notes_revision_in_session(session, uid)
    await session.flush()
    return True


async def retire_note(
    user_id: int,
    slug: str,
    *,
    record_rejection: bool = False,
    reason: str = "user_retire",
) -> bool:
    """将单条活跃手记置为 retired，可选记入 30 天拒绝清单并递增 notes_revision。"""
    async with session_scope() as session:
        return await retire_note_in_session(
            session,
            user_id,
            slug,
            record_rejection=record_rejection,
            reason=reason,
            bump_revision=True,
        )


async def restore_note(user_id: int, slug: str) -> bool:
    """从 retired 一键捞回手记到 active，清除 expires_at 与拒绝记录并递增 notes_revision。"""
    uid = validate_user_id(user_id)
    clean_slug = validate_slug(slug)
    async with session_scope() as session:
        await lock_user_meta_in_session(session, uid)
        row = (
            await session.execute(
                select(CoachNote).where(
                    CoachNote.user_id == uid,
                    CoachNote.slug == clean_slug,
                    CoachNote.status == "retired",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return False

        row.status = "active"
        row.expires_at = None
        row.last_used_at = func.utc_timestamp(3)
        row.updated_at = func.utc_timestamp(3)
        await clear_rejected_in_session(session, uid, clean_slug)
        await bump_notes_revision_in_session(session, uid)
        await session.flush()
        return True


async def delete_note_permanently(
    user_id: int,
    slug: str,
    *,
    record_rejection: bool = True,
) -> bool:
    """彻底删除单条手记（active 或 retired）。"""
    uid = validate_user_id(user_id)
    clean_slug = validate_slug(slug)
    async with session_scope() as session:
        await lock_user_meta_in_session(session, uid)
        row = (
            await session.execute(
                select(CoachNote).where(
                    CoachNote.user_id == uid,
                    CoachNote.slug == clean_slug,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return False

        title = row.title or clean_slug
        hook = row.hook or ""
        await session.execute(
            delete(CoachNote).where(CoachNote.user_id == uid, CoachNote.slug == clean_slug)
        )
        if record_rejection:
            await record_rejected_in_session(
                session,
                uid,
                slug=clean_slug,
                title=title,
                hook=hook,
                reason="user_delete",
            )
        await bump_notes_revision_in_session(session, uid)
        return True


async def toggle_pin(user_id: int, slug: str, pinned: bool) -> NoteEntry | None:
    """置顶或取消置顶活跃手记（置顶条目不参与自动淘汰）。"""
    uid = validate_user_id(user_id)
    clean_slug = validate_slug(slug)
    async with session_scope() as session:
        await lock_user_meta_in_session(session, uid)
        row = (
            await session.execute(
                select(CoachNote).where(
                    CoachNote.user_id == uid,
                    CoachNote.slug == clean_slug,
                    CoachNote.status == "active",
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None

        row.pinned = 1 if pinned else 0
        row.updated_at = func.utc_timestamp(3)
        await bump_notes_revision_in_session(session, uid)
        await session.flush()
        await session.refresh(row)
        return _row_to_note(row, utcnow())


async def forget_by_query(user_id: int, query_or_slug: str) -> dict[str, Any]:
    """智能遗忘：精确唯一命中直接移入 retired；多条模糊命中返回候选列表让模型当场追问。"""
    uid = validate_user_id(user_id)
    raw = (query_or_slug or "").strip()
    if not raw:
        return {"status": "not_found", "candidates": []}

    try:
        slug = validate_slug(raw)
        if await retire_note(uid, slug, record_rejection=True, reason="user_forget"):
            return {"status": "forgotten", "slug": slug, "candidates": []}
    except SandboxViolation:
        pass

    matches = await search_notes(uid, raw, include_retired=False, limit=5)
    if not matches:
        return {"status": "not_found", "candidates": []}
    if len(matches) == 1 and matches[0]["matchScore"] >= 0.65:
        slug = matches[0]["slug"]
        await retire_note(uid, slug, record_rejection=True, reason="user_forget")
        return {"status": "forgotten", "slug": slug, "title": matches[0]["title"], "candidates": []}
    return {"status": "ambiguous", "candidates": matches}


async def retire_stale_notes(user_id: int, *, now: datetime | None = None) -> list[str]:
    """单用户小事务淘汰：过期手记 + 超过 30 条且 45 天未用的非置顶手记优雅淡出，并同步递增 notes_revision。"""
    uid = validate_user_id(user_id)
    ref_now = now or utcnow()
    ref_date: date = ref_now.astimezone(timezone.utc).date() if ref_now.tzinfo else ref_now.date()
    max_lines = max(5, int(settings.memory_index_max_lines))
    retire_days = float(settings.memory_retire_unused_days)

    async with session_scope() as session:
        await lock_user_meta_in_session(session, uid)
        rows = (
            await session.execute(
                select(CoachNote).where(CoachNote.user_id == uid, CoachNote.status == "active")
            )
        ).scalars().all()
        if not rows:
            return []

        entries = _sort_notes([_row_to_note(r, ref_now) for r in rows])
        by_slug = {r.slug: r for r in rows}
        retired_slugs: list[str] = []

        for idx, note in enumerate(entries):
            if note.pinned:
                continue
            row = by_slug[note.slug]
            expired = bool(row.expires_at is not None and row.expires_at < ref_date)
            last_dt = _parse_dt(note.last_used_at) or _parse_dt(note.created) or ref_now
            unused_days = (ref_now - last_dt).total_seconds() / 86400.0
            overflow_stale = idx >= max_lines and unused_days >= retire_days
            if expired or overflow_stale:
                retired_slugs.append(note.slug)

        if retired_slugs:
            await session.execute(
                update(CoachNote)
                .where(
                    CoachNote.user_id == uid,
                    CoachNote.slug.in_(retired_slugs),
                    CoachNote.status == "active",
                )
                .values(status="retired", updated_at=func.utc_timestamp(3))
            )
            await bump_notes_revision_in_session(session, uid)

        return retired_slugs


async def get_recent_session_summaries(user_id: int, limit: int = 2) -> list[dict[str, str]]:
    uid = validate_user_id(user_id)
    async with session_scope() as session:
        row = (
            await session.execute(
                select(CoachUserMeta.latest_session_summaries).where(CoachUserMeta.user_id == uid)
            )
        ).scalar_one_or_none()
        if not isinstance(row, list):
            return []
        return row[-max(1, int(limit)) :]


async def record_session_summary(user_id: int, conv_id: str, summary: str) -> None:
    uid = validate_user_id(user_id)
    clean = (summary or "").strip()[:160]
    if not clean:
        return
    async with session_scope() as session:
        await ensure_user_meta(session, uid)
        row = (
            await session.execute(
                select(CoachUserMeta).where(CoachUserMeta.user_id == uid).with_for_update()
            )
        ).scalar_one()
        existing = row.latest_session_summaries if isinstance(row.latest_session_summaries, list) else []
        rows = [
            item
            for item in existing
            if isinstance(item, dict) and item.get("conversationId") != conv_id
        ]
        rows.append({"conversationId": conv_id, "summary": clean, "updatedAt": utcnow_iso()})
        row.latest_session_summaries = rows[-5:]
        row.updated_at = func.utc_timestamp(3)
        await session.flush()


async def get_extract_watermark(user_id: int, conv_id: str) -> int:
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        val = (
            await session.execute(
                select(CoachConversation.extract_watermark).where(
                    CoachConversation.id == cid,
                    CoachConversation.user_id == uid,
                )
            )
        ).scalar_one_or_none()
        return int(val or 0)


async def set_extract_watermark(user_id: int, conv_id: str, seq: int) -> None:
    uid = validate_user_id(user_id)
    cid = validate_conv_id(conv_id)
    async with session_scope() as session:
        await session.execute(
            update(CoachConversation)
            .where(CoachConversation.id == cid, CoachConversation.user_id == uid)
            .values(extract_watermark=int(seq))
        )


async def get_daily_extract_count(user_id: int, day_str: str) -> int:
    return await get_daily_quota("s1", validate_user_id(user_id), day_str)


async def increment_daily_extract_count(user_id: int, day_str: str) -> int:
    return await incr_daily_quota("s1", validate_user_id(user_id), day_str)


async def get_daily_consolidate_count(user_id: int, day_str: str) -> int:
    return await get_daily_quota("s2", validate_user_id(user_id), day_str)


async def increment_daily_consolidate_count(user_id: int, day_str: str) -> int:
    return await incr_daily_quota("s2", validate_user_id(user_id), day_str)
