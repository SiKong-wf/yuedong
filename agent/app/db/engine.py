"""SQLAlchemy 2.0 AsyncEngine 生命周期、短事务会话与 UTC 时间编解码工具。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ..config import settings

logger = logging.getLogger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_engine_url: str | None = None
_engine_loop: asyncio.AbstractEventLoop | None = None


def _current_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def get_engine() -> AsyncEngine:
    """获取进程内复用的 AsyncEngine；若配置 URL 或事件循环切换则安全重建。"""
    global _engine, _session_factory, _engine_url, _engine_loop
    url = settings.resolved_mysql_url
    loop = _current_loop()
    if (
        _engine is not None
        and _engine_url == url
        and (_engine_loop is None or loop is None or _engine_loop is loop)
    ):
        return _engine

    _engine = create_async_engine(
        url,
        pool_size=max(2, int(settings.mysql_pool_size)),
        max_overflow=max(0, int(settings.mysql_max_overflow)),
        pool_recycle=max(60, int(settings.mysql_pool_recycle)),
        pool_timeout=max(1.0, float(settings.mysql_pool_timeout)),
        pool_pre_ping=True,
        echo=False,
    )
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    _engine_url = url
    _engine_loop = loop
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


async def init_db() -> None:
    """启动预热连接池（不执行 DDL，DDL 统一由 Alembic 管控）。"""
    engine = get_engine()
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def close_db() -> None:
    """优雅停机关闭 SQLAlchemy AsyncEngine 连接池。"""
    global _engine, _session_factory, _engine_url, _engine_loop
    engine = _engine
    loop = _engine_loop
    _engine = None
    _session_factory = None
    _engine_url = None
    _engine_loop = None
    if engine is not None:
        cur = _current_loop()
        if loop is None or cur is None or loop is cur:
            try:
                await engine.dispose()
            except Exception as exc:  # noqa: BLE001
                logger.warning("关闭 MySQL 连接池异常：%s", exc)


async def ping_db() -> bool:
    """轻量探活 MySQL（供 /agent/health 使用）。"""
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("MySQL 探活失败：%s", exc)
        return False


def checked_out_connections() -> int:
    """返回当前正在占用的连接池连接数（用于监控与短事务零占用单测断言）。"""
    if _engine is None:
        return 0
    pool = _engine.pool
    fn = getattr(pool, "checkedout", None)
    return int(fn()) if callable(fn) else 0


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """严格短事务作用域：正常退出自动 commit，异常自动 rollback 并立即归还连接。"""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def fmt_utc_iso(dt: datetime | None) -> str:
    """将 MySQL DATETIME(3)（约定为 UTC 无时区）格式化为 ISO-8601 Z 字符串。"""
    if dt is None:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat() + "Z"


def parse_utc_dt(value: Any) -> datetime | None:
    """解析 ISO 字符串或 datetime 为 MySQL DATETIME(3) 兼容的 naive UTC datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    else:
        raw = str(value).strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            try:
                dt = datetime.strptime(raw[:10], "%Y-%m-%d")
            except ValueError:
                return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    # 对齐 MySQL DATETIME(3) 毫秒精度
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)


def parse_utc_date(value: Any) -> date | None:
    """解析 YYYY-MM-DD / date / datetime 为 SQL DATE。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None
