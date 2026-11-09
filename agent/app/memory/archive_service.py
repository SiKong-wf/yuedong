"""会话归档：把整段会话导出为确定性 gzip JSONL 快照并写入对象存储。

在架构中的角色：冷数据出口。归档内容包含消息正文、工具步骤和 token 统计，写入
agent_archive 清单表；文件实体由 archive_store 负责落盘/上传。

被谁调用：memory/jobs.py 的 archive_conversation 任务（手动归档、删除会话、空闲会话维护）。
依赖：archive_store.get_archive_store、config.settings（retention）、models。
"""

import gzip
import hashlib
import json
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..archive_store import get_archive_store
from ..config import settings
from .models import AgentArchive, Conversation, Message, utcnow

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1


async def archive_conversation(
        session: AsyncSession,
        conversation_id: str,
        user_id: int,
) -> AgentArchive | None:
    """为会话生成一份快照，返回归档记录（无需归档时返回已有记录或 None）。

    幂等：已有 ready 快照且覆盖到最后一条消息时直接复用，不重复生成；否则
    snapshot_version + 1 生成新版本。会话不存在或没有消息时返回 None。
    """
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    if conversation is None:
        return None

    latest = await session.scalar(
        select(AgentArchive)
        .where(
            AgentArchive.conversation_id == conversation_id,
            AgentArchive.user_id == user_id,
        )
        .order_by(AgentArchive.snapshot_version.desc())
        .limit(1)
    )
    # 只有“已就绪且覆盖到当前最新 seq”的快照才算完整，否则需要重新归档
    if (
            latest is not None
            and latest.status == "ready"
            and (latest.message_to_seq or 0) >= conversation.message_count
    ):
        return latest

    messages = list(await session.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.user_id == user_id,
        )
        .order_by(Message.seq)
    ))
    if not messages:
        return None

    now = utcnow()
    version = (latest.snapshot_version + 1) if latest else 1
    # 第一行是 header，便于读取时先校验 schema 版本和归属，再逐行解析消息
    header = {
        "schema_version": SCHEMA_VERSION,
        "conversation_id": conversation_id,
        "user_id": user_id,
        "title": conversation.title,
        "exported_at": now.isoformat(),
    }
    lines = [json.dumps(header, ensure_ascii=False)]
    for message in messages:
        lines.append(json.dumps({
            "id": message.id,
            "seq": message.seq,
            "role": message.role,
            "content": message.content,
            "status": message.status,
            "steps": message.steps_json,
            "model": message.model,
            "prompt_tokens": message.prompt_tokens,
            "completion_tokens": message.completion_tokens,
            "created_at": message.created_at.isoformat(),
        }, ensure_ascii=False, default=str))

    raw = ("\n".join(lines) + "\n").encode("utf-8")
    # mtime=0 让相同内容产生完全相同的字节，checksum 才能作为内容指纹使用
    payload = gzip.compress(raw, mtime=0)
    checksum = hashlib.sha256(payload).hexdigest()
    # key 按 tenant/user/conversation/version 分层，便于按用户或会话前缀列举与清理
    object_key = (
        f"tenant=0/user={user_id}/conversation={conversation_id}/"
        f"v{version}/messages.jsonl.gz"
    )
    manifest_key = (
        f"tenant=0/user={user_id}/conversation={conversation_id}/"
        f"v{version}/manifest.json"
    )
    # manifest 单独存一份，恢复时无需解压就能拿到范围、大小和校验和
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "conversation_id": conversation_id,
        "user_id": user_id,
        "title": conversation.title,
        "snapshot_version": version,
        "message_count": len(messages),
        "message_from_seq": messages[0].seq,
        "message_to_seq": messages[-1].seq,
        "size_bytes": len(payload),
        "checksum_sha256": checksum,
        "archived_at": now.isoformat(),
    }

    store = get_archive_store()
    store.put(object_key, payload, "application/gzip")
    store.put(
        manifest_key,
        json.dumps(manifest, ensure_ascii=False).encode("utf-8"),
        "application/json",
    )

    row = AgentArchive(
        conversation_id=conversation_id,
        user_id=user_id,
        snapshot_version=version,
        object_key=object_key,
        manifest_key=manifest_key,
        format="jsonl.gz",
        schema_version=SCHEMA_VERSION,
        message_from_seq=messages[0].seq,
        message_to_seq=messages[-1].seq,
        message_count=len(messages),
        size_bytes=len(payload),
        checksum_sha256=checksum,
        status="ready",
        archived_at=now,
        expires_at=now + timedelta(days=settings.archive_retention_days),
    )
    session.add(row)
    await session.commit()
    logger.info(
        "archived conversation=%s version=%s messages=%s size=%s",
        conversation_id,
        version,
        len(messages),
        len(payload),
    )
    return row
