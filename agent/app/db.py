"""数据库连接层：PostgreSQL + asyncpg 的全局引擎与会话工厂。

在架构中的角色：Agent 侧所有持久化（会话、消息、摘要、长期记忆、任务、归档）都经过
这里。业务代码通过 `async with SessionLocal() as session` 获取独立会话，不共享连接。

依赖：config.settings.database_url。
"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .config import settings

# pool_pre_ping 避免使用被数据库/中间件断开的空闲连接；1800 秒回收长连接
engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
)

# expire_on_commit=False：提交后仍可读已加载字段，便于接口层序列化
SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖注入用会话生成器（当前路由多自行开 session，此处保留给扩展）。"""
    async with SessionLocal() as session:
        yield session
