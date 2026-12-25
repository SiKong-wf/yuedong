"""动态长期记忆存储：notes/*.md（唯一真相）+ retired/*.md（淡出冷备）+ MEMORY.md（派生目录缓存）。

设计要点：
1. 四类封闭枚举：profile / feedback / goal / episode；
2. 唯一真相在 notes/*.md，MEMORY.md 永远由代码按保留分自动重建（≤30 行），超限不丢数据；
3. 引用遥测只在 read_note 或回答显式引用时累加 used_count，目录展示不注水；
4. 保留分 = ln(used_count + 1) × 0.5^(days_since_used / 30) - 0.08 × age_months，保护“老但常用”。
"""

import hashlib
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..config import settings
from .models import ALLOWED_NOTE_TYPES, NoteEntry
from .sandbox import (
    SandboxViolation,
    atomic_write_json,
    atomic_write_text,
    parse_frontmatter,
    read_json,
    render_frontmatter,
    safe_join,
    user_lock,
    utcnow,
    utcnow_iso,
    validate_slug,
)

TYPE_PRIORITY = {"profile": 0, "feedback": 1, "goal": 2, "episode": 3}
_NON_ASCII_SLUG = re.compile(r"[^a-z0-9_-]+")
_MULTI_DASH = re.compile(r"-+")
_FORGET_PREFIX = re.compile(r"^(请|帮我|麻烦)?\s*(忘掉|忘记|别记|不要记|删除|删掉)\s*")


def _notes_dir(user_id: int) -> Path:
    path = safe_join(user_id, "notes")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _retired_dir(user_id: int) -> Path:
    path = safe_join(user_id, "retired")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _index_path(user_id: int) -> Path:
    return safe_join(user_id, "MEMORY.md")


def _meta_path(user_id: int) -> Path:
    return safe_join(user_id, "_meta.json")


def _load_meta(user_id: int) -> dict[str, Any]:
    data = read_json(_meta_path(user_id), {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("usage", {})
    data.setdefault("watermarks", {})
    data.setdefault("latestSessionSummaries", [])
    data.setdefault("rejectedNotes", [])
    data.setdefault("notesRevision", 0)
    return data


def _save_meta(user_id: int, meta: dict[str, Any]) -> None:
    atomic_write_json(_meta_path(user_id), meta)


def _bump_revision(meta: dict[str, Any]) -> int:
    new_rev = int(meta.get("notesRevision") or 0) + 1
    meta["notesRevision"] = new_rev
    return new_rev


def _prune_rejected_rows(rows: Any, *, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    cutoff = utcnow() - timedelta(days=max(1, int(days)))
    valid: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        ts = _parse_dt(item.get("rejectedAt"))
        if ts is not None and ts < cutoff:
            continue
        if not str(item.get("slug") or "").strip() and not str(item.get("title") or "").strip():
            continue
        valid.append(item)
    return valid[-max(1, int(limit)) :]


def _record_rejected_in_meta(
    meta: dict[str, Any],
    *,
    slug: str,
    title: str,
    hook: str = "",
    reason: str = "user_undo",
) -> None:
    rows = _prune_rejected_rows(meta.get("rejectedNotes"))
    clean_slug = (slug or "").strip().lower()
    rows = [r for r in rows if str(r.get("slug") or "").strip().lower() != clean_slug]
    rows.append({
        "slug": clean_slug,
        "title": (title or clean_slug).strip()[:40],
        "hook": (hook or "").strip()[:50],
        "reason": reason,
        "rejectedAt": utcnow_iso(),
    })
    meta["rejectedNotes"] = rows[-20:]


def _clear_rejected_in_meta(meta: dict[str, Any], slug: str) -> None:
    rows = meta.get("rejectedNotes")
    if not isinstance(rows, list):
        return
    clean_slug = (slug or "").strip().lower()
    meta["rejectedNotes"] = [
        r for r in rows if isinstance(r, dict) and str(r.get("slug") or "").strip().lower() != clean_slug
    ]


def get_notes_revision(user_id: int) -> int:
    """读取用户笔记仓乐观版本号，用于后台整合落盘前检测并发手改。"""
    return int(_load_meta(user_id).get("notesRevision") or 0)


def get_recent_rejected_notes(user_id: int, *, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    """返回用户近期主动撤销/淡出/删除的记忆清单，防止后台慢通道复活已拒绝记忆。"""
    meta = _load_meta(user_id)
    return _prune_rejected_rows(meta.get("rejectedNotes"), days=days, limit=limit)


def _parse_dt(text: str | None) -> datetime | None:
    raw = (text or "").strip()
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
    """生成合规且可读的 ASCII slug，避免非 ASCII 路径或重复碰撞。"""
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

    # 刚创建尚未被用过的新笔记给一个初始曝光基数，避免创建当天就被挤出目录
    effective_count = note.used_count if note.used_count > 0 else (1 if days_since_used <= 7 else 0)
    recency_decay = 0.5 ** (days_since_used / 30.0)
    return math.log(effective_count + 1) * recency_decay - 0.08 * age_months


def _parse_note_file(path: Path, status: str, usage_map: dict[str, Any], now: datetime) -> NoteEntry | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    meta, body = parse_frontmatter(raw)
    slug = str(meta.get("slug") or path.stem).strip().lower()
    note_type = str(meta.get("type") or "profile").strip().lower()
    if note_type not in ALLOWED_NOTE_TYPES:
        note_type = "profile"

    usage = usage_map.get(slug) if isinstance(usage_map.get(slug), dict) else {}
    entry = NoteEntry(
        slug=slug,
        note_type=note_type,
        title=str(meta.get("title") or slug).strip(),
        hook=str(meta.get("hook") or "").strip(),
        body=body,
        why=str(meta.get("why") or "").strip(),
        how_to_apply=str(meta.get("how_to_apply") or "").strip(),
        created=str(meta.get("created") or "").strip(),
        modified=str(meta.get("modified") or "").strip(),
        expires=str(meta.get("expires")).strip() if meta.get("expires") else None,
        pinned=bool(meta.get("pinned", False)),
        status=status,
        used_count=int(usage.get("usedCount") or 0),
        last_used_at=usage.get("lastUsedAt"),
    )
    entry.score = compute_retention_score(entry, now)
    return entry


def _render_note_file(entry: NoteEntry) -> str:
    meta: dict[str, Any] = {
        "slug": entry.slug,
        "type": entry.note_type,
        "title": entry.title,
        "hook": entry.hook,
        "why": entry.why,
        "how_to_apply": entry.how_to_apply,
        "created": entry.created,
        "modified": entry.modified,
        "expires": entry.expires,
        "pinned": entry.pinned,
    }
    body_parts = [entry.body.strip()] if entry.body.strip() else []
    if entry.why and f"**Why:**" not in entry.body:
        body_parts.append(f"**Why:** {entry.why}")
    if entry.how_to_apply and f"**How to apply:**" not in entry.body:
        body_parts.append(f"**How to apply:** {entry.how_to_apply}")
    return render_frontmatter(meta, "\n\n".join(body_parts))


def list_notes(user_id: int, *, include_retired: bool = False) -> list[NoteEntry]:
    """列出用户的活跃手记（及可选的已淡出手记），按置顶 + 保留分倒序排列。"""
    now = utcnow()
    meta = _load_meta(user_id)
    usage_map = meta.get("usage") or {}

    results: list[NoteEntry] = []
    for file in sorted(_notes_dir(user_id).glob("*.md")):
        entry = _parse_note_file(file, "active", usage_map, now)
        if entry is not None:
            results.append(entry)

    if include_retired:
        for file in sorted(_retired_dir(user_id).glob("*.md")):
            entry = _parse_note_file(file, "retired", usage_map, now)
            if entry is not None:
                results.append(entry)

    results.sort(
        key=lambda n: (
            0 if n.status == "active" else 1,
            0 if n.pinned else 1,
            -n.score,
            TYPE_PRIORITY.get(n.note_type, 9),
            n.slug,
        )
    )
    return results


def _rebuild_index_unlocked(user_id: int) -> str:
    """从 notes/*.md 重新生成 MEMORY.md 目录页（派生缓存，≤30 行 / ≤2000 字）。"""
    active = list_notes(user_id, include_retired=False)
    active.sort(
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

    for note in active[:max_lines]:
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
    elif len(active) > len(lines) - 1:
        hidden = len(active) - (len(lines) - 1)
        lines.append(f"（另有 {hidden} 条较冷门手记未展示，可用 search_notes 检索）")

    content = "\n".join(lines) + "\n"
    atomic_write_text(_index_path(user_id), content)
    return content


def read_index(user_id: int) -> str:
    """读取 MEMORY.md 目录页；若不存在则自动从 notes/*.md 重建。"""
    path = _index_path(user_id)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    return _rebuild_index_unlocked(user_id).strip()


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
    """新增或更新一条手记并原子重建 MEMORY.md。"""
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

    # episode 若未指定有效期，自动补默认 +14 天
    clean_expires = (expires or "").strip() or None
    if clean_type == "episode" and not clean_expires:
        clean_expires = (utcnow() + timedelta(days=14)).strftime("%Y-%m-%d")

    resolved_slug = make_slug(clean_type, clean_title, slug)
    now_iso = utcnow_iso()

    async with user_lock(user_id):
        target = safe_join(user_id, "notes", f"{resolved_slug}.md")
        retired_target = safe_join(user_id, "retired", f"{resolved_slug}.md")
        created = now_iso[:10]
        if target.exists():
            old_meta, _ = parse_frontmatter(target.read_text(encoding="utf-8"))
            created = str(old_meta.get("created") or created)
            if not pinned:
                pinned = bool(old_meta.get("pinned", False))
        elif retired_target.exists():
            retired_target.unlink()

        entry = NoteEntry(
            slug=resolved_slug,
            note_type=clean_type,
            title=clean_title,
            hook=clean_hook,
            body=clean_body,
            why=clean_why,
            how_to_apply=clean_how,
            created=created,
            modified=now_iso,
            expires=clean_expires,
            pinned=pinned,
            status="active",
        )
        atomic_write_text(target, _render_note_file(entry))
        fresh_meta = _load_meta(user_id)
        if clear_rejection:
            _clear_rejected_in_meta(fresh_meta, resolved_slug)
        _bump_revision(fresh_meta)
        _save_meta(user_id, fresh_meta)
        _rebuild_index_unlocked(user_id)
        return entry


async def read_note(user_id: int, slug: str, *, track_usage: bool = True) -> NoteEntry | None:
    """按 slug 精读单篇手记正文；track_usage=True 时记录真实引用遥测。"""
    clean_slug = validate_slug(slug)
    now = utcnow()
    meta = _load_meta(user_id)
    usage_map = meta.get("usage") or {}

    active_path = safe_join(user_id, "notes", f"{clean_slug}.md")
    retired_path = safe_join(user_id, "retired", f"{clean_slug}.md")

    entry: NoteEntry | None = None
    if active_path.exists():
        entry = _parse_note_file(active_path, "active", usage_map, now)
    elif retired_path.exists():
        entry = _parse_note_file(retired_path, "retired", usage_map, now)

    if entry is None:
        return None

    if track_usage:
        async with user_lock(user_id):
            fresh_meta = _load_meta(user_id)
            usage = fresh_meta["usage"].setdefault(clean_slug, {"usedCount": 0, "lastUsedAt": None})
            usage["usedCount"] = int(usage.get("usedCount") or 0) + 1
            usage["lastUsedAt"] = utcnow_iso()
            _save_meta(user_id, fresh_meta)
            entry.used_count = usage["usedCount"]
            entry.last_used_at = usage["lastUsedAt"]
            entry.score = compute_retention_score(entry, utcnow())
    return entry


def _overlap_score(query: str, text: str) -> float:
    q = (query or "").strip().lower()
    t = (text or "").strip().lower()
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    # 中文 2-gram + 英文词元匹配，轻量且不依赖向量模型
    tokens = [tok for tok in re.split(r"[\s,，。、；;?!？！]+", q) if len(tok) >= 2]
    bigrams = {q[i : i + 2] for i in range(max(0, len(q) - 1)) if not q[i : i + 2].isspace()}
    terms = set(tokens) | bigrams
    if not terms:
        return 0.0
    hits = sum(1 for term in terms if term in t)
    return hits / len(terms)


def search_notes(user_id: int, query: str, *, include_retired: bool = True, limit: int = 8) -> list[dict[str, Any]]:
    """基于 jieba+单字字段加权 BM25 检索全部手记（覆盖活跃与已淡出），兼顾精确命中与长尾召回。"""
    q = _FORGET_PREFIX.sub("", (query or "").strip()).strip()
    if not q:
        return []
    notes = list_notes(user_id, include_retired=include_retired)
    if not notes:
        return []

    # 懒加载词元化器，保持 ops_mcp 等轻量工具顶层零重依赖
    from collections import Counter
    from ..rag.retriever import query_content_words, tokenize_lexical

    q_lower = q.lower()
    q_tokens = tokenize_lexical(q)
    q_tf = Counter(q_tokens)
    q_words = query_content_words(q)

    # 字段加权词袋：slug/title/hook 权重 x2，正文/why/how_to_apply 权重 x1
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


async def retire_note(
    user_id: int,
    slug: str,
    *,
    record_rejection: bool = False,
    reason: str = "user_retire",
) -> bool:
    """将单条活跃手记移入 retired/ 并重建目录；用户主动撤销/淡出时记入近期拒绝清单。"""
    clean_slug = validate_slug(slug)
    async with user_lock(user_id):
        src = safe_join(user_id, "notes", f"{clean_slug}.md")
        if not src.exists():
            return False
        note_meta: dict[str, Any] = {}
        if record_rejection:
            try:
                note_meta, _ = parse_frontmatter(src.read_text(encoding="utf-8"))
            except OSError:
                note_meta = {}
        dst = safe_join(user_id, "retired", f"{clean_slug}.md")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.replace(dst)
        fresh_meta = _load_meta(user_id)
        if record_rejection:
            _record_rejected_in_meta(
                fresh_meta,
                slug=clean_slug,
                title=str(note_meta.get("title") or clean_slug),
                hook=str(note_meta.get("hook") or ""),
                reason=reason,
            )
        _bump_revision(fresh_meta)
        _save_meta(user_id, fresh_meta)
        _rebuild_index_unlocked(user_id)
        return True


async def restore_note(user_id: int, slug: str) -> bool:
    """从 retired/ 一键捞回手记到 notes/，并刷新时间与目录。"""
    clean_slug = validate_slug(slug)
    async with user_lock(user_id):
        src = safe_join(user_id, "retired", f"{clean_slug}.md")
        if not src.exists():
            return False
        dst = safe_join(user_id, "notes", f"{clean_slug}.md")
        dst.parent.mkdir(parents=True, exist_ok=True)
        # 若原已过期，恢复时顺手清除 expires，防止次日维护立刻再次淡出
        meta, body = parse_frontmatter(src.read_text(encoding="utf-8"))
        meta["expires"] = None
        meta["modified"] = utcnow_iso()
        atomic_write_text(dst, render_frontmatter(meta, body))
        src.unlink()
        fresh_meta = _load_meta(user_id)
        usage = fresh_meta["usage"].setdefault(clean_slug, {"usedCount": 0, "lastUsedAt": None})
        usage["lastUsedAt"] = utcnow_iso()
        _clear_rejected_in_meta(fresh_meta, clean_slug)
        _bump_revision(fresh_meta)
        _save_meta(user_id, fresh_meta)
        _rebuild_index_unlocked(user_id)
        return True


async def delete_note_permanently(
    user_id: int,
    slug: str,
    *,
    record_rejection: bool = True,
) -> bool:
    """彻底删除单条手记（支持删除 notes/ 或 retired/ 下的文件）。"""
    clean_slug = validate_slug(slug)
    async with user_lock(user_id):
        removed = False
        note_meta: dict[str, Any] = {}
        for folder in ("notes", "retired"):
            path = safe_join(user_id, folder, f"{clean_slug}.md")
            if path.exists():
                if record_rejection and not note_meta:
                    try:
                        note_meta, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
                    except OSError:
                        note_meta = {}
                path.unlink()
                removed = True
        if removed:
            fresh_meta = _load_meta(user_id)
            fresh_meta.get("usage", {}).pop(clean_slug, None)
            if record_rejection:
                _record_rejected_in_meta(
                    fresh_meta,
                    slug=clean_slug,
                    title=str(note_meta.get("title") or clean_slug),
                    hook=str(note_meta.get("hook") or ""),
                    reason="user_delete",
                )
            _bump_revision(fresh_meta)
            _save_meta(user_id, fresh_meta)
            _rebuild_index_unlocked(user_id)
        return removed


async def toggle_pin(user_id: int, slug: str, pinned: bool) -> NoteEntry | None:
    """置顶或取消置顶手记（置顶条目不参与自动淘汰）。"""
    clean_slug = validate_slug(slug)
    async with user_lock(user_id):
        path = safe_join(user_id, "notes", f"{clean_slug}.md")
        if not path.exists():
            return None
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        meta["pinned"] = bool(pinned)
        meta["modified"] = utcnow_iso()
        atomic_write_text(path, render_frontmatter(meta, body))
        fresh_meta = _load_meta(user_id)
        _bump_revision(fresh_meta)
        _save_meta(user_id, fresh_meta)
        _rebuild_index_unlocked(user_id)
        return _parse_note_file(path, "active", fresh_meta.get("usage") or {}, utcnow())


async def forget_by_query(user_id: int, query_or_slug: str) -> dict[str, Any]:
    """智能遗忘：精确唯一命中直接移入 retired/；多条模糊命中返回候选列表让模型当场追问。"""
    raw = (query_or_slug or "").strip()
    if not raw:
        return {"status": "not_found", "candidates": []}

    # 1. 尝试直接作为 slug 精确命中
    try:
        slug = validate_slug(raw)
        if safe_join(user_id, "notes", f"{slug}.md").exists():
            await retire_note(user_id, slug, record_rejection=True, reason="user_forget")
            return {"status": "forgotten", "slug": slug, "candidates": []}
    except SandboxViolation:
        pass

    # 2. 在活跃手记中模糊检索
    matches = search_notes(user_id, raw, include_retired=False, limit=5)
    if not matches:
        return {"status": "not_found", "candidates": []}
    if len(matches) == 1 and matches[0]["matchScore"] >= 0.65:
        slug = matches[0]["slug"]
        await retire_note(user_id, slug, record_rejection=True, reason="user_forget")
        return {"status": "forgotten", "slug": slug, "title": matches[0]["title"], "candidates": []}
    return {"status": "ambiguous", "candidates": matches}


async def retire_stale_notes(user_id: int) -> list[str]:
    """定期维护：把过期的 episode/goal 以及超 45 天未用且挤出前 30 名的非置顶笔记优雅淡出到 retired/。"""
    now = utcnow()
    retired_slugs: list[str] = []
    async with user_lock(user_id):
        active = list_notes(user_id, include_retired=False)
        max_lines = max(5, settings.memory_index_max_lines)
        for idx, note in enumerate(active):
            if note.pinned:
                continue
            expired = False
            if note.expires:
                exp_dt = _parse_dt(note.expires)
                if exp_dt is not None and exp_dt < now:
                    expired = True
            last_dt = _parse_dt(note.last_used_at) or _parse_dt(note.created) or now
            unused_days = (now - last_dt).total_seconds() / 86400.0
            overflow_stale = idx >= max_lines and unused_days >= settings.memory_retire_unused_days

            if expired or overflow_stale:
                src = safe_join(user_id, "notes", f"{note.slug}.md")
                dst = safe_join(user_id, "retired", f"{note.slug}.md")
                if src.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    src.replace(dst)
                    retired_slugs.append(note.slug)
        if retired_slugs:
            fresh_meta = _load_meta(user_id)
            _bump_revision(fresh_meta)
            _save_meta(user_id, fresh_meta)
            _rebuild_index_unlocked(user_id)
    return retired_slugs


def get_recent_session_summaries(user_id: int, limit: int = 2) -> list[dict[str, str]]:
    meta = _load_meta(user_id)
    rows = meta.get("latestSessionSummaries")
    if not isinstance(rows, list):
        return []
    return rows[-limit:]


async def record_session_summary(user_id: int, conv_id: str, summary: str) -> None:
    clean = (summary or "").strip()[:160]
    if not clean:
        return
    async with user_lock(user_id):
        meta = _load_meta(user_id)
        rows = [
            item for item in (meta.get("latestSessionSummaries") or [])
            if isinstance(item, dict) and item.get("conversationId") != conv_id
        ]
        rows.append({"conversationId": conv_id, "summary": clean, "updatedAt": utcnow_iso()})
        meta["latestSessionSummaries"] = rows[-5:]
        _save_meta(user_id, meta)


def get_extract_watermark(user_id: int, conv_id: str) -> int:
    meta = _load_meta(user_id)
    return int((meta.get("watermarks") or {}).get(conv_id) or 0)


async def set_extract_watermark(user_id: int, conv_id: str, seq: int) -> None:
    async with user_lock(user_id):
        meta = _load_meta(user_id)
        meta.setdefault("watermarks", {})[conv_id] = int(seq)
        _save_meta(user_id, meta)


def get_daily_extract_count(user_id: int, day_str: str) -> int:
    meta = _load_meta(user_id)
    daily = meta.get("dailyExtract")
    if not isinstance(daily, dict):
        return 0
    return int(daily.get(day_str) or 0)


async def increment_daily_extract_count(user_id: int, day_str: str) -> int:
    """递增当日后台记忆抽取次数，仅保留最近 7 天键值防 _meta.json 膨胀。"""
    async with user_lock(user_id):
        meta = _load_meta(user_id)
        daily = meta.get("dailyExtract")
        if not isinstance(daily, dict):
            daily = {}
        new_count = int(daily.get(day_str) or 0) + 1
        daily[day_str] = new_count
        for old_day in sorted(daily.keys())[:-7]:
            daily.pop(old_day, None)
        meta["dailyExtract"] = daily
        _save_meta(user_id, meta)
        return new_count


def get_daily_consolidate_count(user_id: int, day_str: str) -> int:
    meta = _load_meta(user_id)
    daily = meta.get("dailyConsolidate")
    if not isinstance(daily, dict):
        return 0
    return int(daily.get(day_str) or 0)


async def increment_daily_consolidate_count(user_id: int, day_str: str) -> int:
    """递增当日 Stage 2 整合次数，仅保留最近 7 天键值防 _meta.json 膨胀。"""
    async with user_lock(user_id):
        meta = _load_meta(user_id)
        daily = meta.get("dailyConsolidate")
        if not isinstance(daily, dict):
            daily = {}
        new_count = int(daily.get(day_str) or 0) + 1
        daily[day_str] = new_count
        for old_day in sorted(daily.keys())[:-7]:
            daily.pop(old_day, None)
        meta["dailyConsolidate"] = daily
        _save_meta(user_id, meta)
        return new_count
