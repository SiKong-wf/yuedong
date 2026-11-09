"""Alembic 运行环境：用应用配置拼数据库 URL，并以 ORM 模型的 metadata 做自动比对。

在架构中的角色：迁移入口，不在业务运行链路中。数据库地址统一取自 app.config.settings，
避免 alembic.ini 与实际运行库不一致；模型元数据来自 app.memory.models.Base。

依赖：app.config.settings、app.memory.models.Base、asyncpg（通过异步引擎）。
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import settings
from app.memory.models import Base

config = context.config
# 连接串里的 % 需要转义，否则会被 configparser 当成插值语法
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL 不连库，使用 literal_binds 让参数直接内联。"""
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """在线模式的同步迁移体，由 run_sync 在异步连接上执行。"""
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """创建一次性异步引擎执行迁移；NullPool 避免连接泄漏到后续进程。"""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """在线模式入口：在独立事件循环里跑异步迁移。"""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
