"""Redis 7 异步协调客户端（仅限锁、脏用户队列、配额、3s 脉搏防连点）。

硬纪律：
- 键统一前缀 `{settings.redis_key_prefix}:*`（默认 `yuedong:coach:*`）；
- 严禁缓存 `coach_health` / `coach_plan` / `coach_note`；
- 前台能力（单会话生成锁、3s 脉搏缓存、发消息入脏队列）：Redis 异常时 Fail-Open；
- 后台能力（Worker 单用户锁、每日配额、全局冷扫锁）：Redis 异常时 Fail-Closed。
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

from redis import asyncio as aioredis
from redis.exceptions import RedisError

from ..config import settings

logger = logging.getLogger(__name__)

_redis: aioredis.Redis | None = None
_redis_url: str | None = None
_redis_loop: asyncio.AbstractEventLoop | None = None

DIRTY_VER_TTL_SECONDS = 7 * 86400
QUOTA_TTL_SECONDS = 2 * 86400

# 1. Lua 验值删锁（防误删他人已接管的锁）
_LUA_RELEASE_LOCK = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
  return redis.call("DEL", KEYS[1])
else
  return 0
end
"""

# 2. Lua 原子入脏队列：递增 dirty_ver（7天过期）+ ZADD LT 保留更早到期时间
_LUA_ENQUEUE_DIRTY = """
local ver = redis.call("INCR", KEYS[2])
redis.call("EXPIRE", KEYS[2], tonumber(ARGV[3]))
redis.call("ZADD", KEYS[1], "LT", tonumber(ARGV[2]), ARGV[1])
return ver
"""

# 3. Lua 原子清理脏用户：仅当 dirty_ver == ver_before 才 ZREM，否则确保仍在队列等待下轮
_LUA_FINALIZE_DIRTY_CLEAR = """
local cur = redis.call("GET", KEYS[2]) or "0"
if cur == ARGV[2] then
  redis.call("ZREM", KEYS[1], ARGV[1])
  return 1
else
  redis.call("ZADD", KEYS[1], "LT", tonumber(ARGV[3]), ARGV[1])
  return 0
end
"""

# 4. Lua 原子重排脏用户：无条件 ZADD 推进下一次执行时间（若期间有新消息则取 min(next_ts, fresh_ready_ts)）
_LUA_FINALIZE_DIRTY_RESCHEDULE = """
local cur = redis.call("GET", KEYS[2]) or "0"
local target = tonumber(ARGV[3])
if cur ~= ARGV[2] then
  local fresh = tonumber(ARGV[4])
  if fresh < target then
    target = fresh
  end
end
redis.call("ZADD", KEYS[1], target, ARGV[1])
return 1
"""

# 5. Lua 原子递增每日配额并设 48h 过期
_LUA_INCR_QUOTA = """
local val = redis.call("INCR", KEYS[1])
if val == 1 then
  redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
return val
"""


class RedisUnavailableError(RuntimeError):
    """Redis 不可达（供后台 Fail-Closed 路径显式识别并跳过本轮任务）。"""


def _current_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _key(*parts: object) -> str:
    prefix = settings.redis_key_prefix.strip().rstrip(":") or "yuedong:coach"
    return ":".join([prefix, *(str(p) for p in parts)])


def get_redis() -> aioredis.Redis:
    """获取进程内复用的 Redis 异步客户端；若配置 URL 或事件循环变化则安全重建。"""
    global _redis, _redis_url, _redis_loop
    url = settings.resolved_redis_url
    loop = _current_loop()
    if (
        _redis is not None
        and _redis_url == url
        and (_redis_loop is None or loop is None or _redis_loop is loop)
    ):
        return _redis

    timeout = max(0.5, float(settings.redis_socket_timeout))
    _redis = aioredis.from_url(
        url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=timeout,
        socket_timeout=timeout,
        health_check_interval=30,
    )
    _redis_url = url
    _redis_loop = loop
    return _redis


async def init_redis() -> bool:
    """启动阶段轻探 Redis；前台允许 Fail-Open，故不可用时只记 warning 不阻断启动。"""
    ok = await ping_redis()
    if not ok:
        logger.warning("Redis 启动探活失败：前台对话将 Fail-Open 运行，后台记忆 Worker 将 Fail-Closed 暂停")
    return ok


async def close_redis() -> None:
    """优雅停机关闭 Redis 连接池。"""
    global _redis, _redis_url, _redis_loop
    client = _redis
    loop = _redis_loop
    _redis = None
    _redis_url = None
    _redis_loop = None
    if client is not None:
        cur = _current_loop()
        if loop is None or cur is None or loop is cur:
            try:
                await client.aclose()
            except Exception as exc:  # noqa: BLE001
                logger.warning("关闭 Redis 连接池异常：%s", exc)


async def ping_redis() -> bool:
    try:
        return bool(await get_redis().ping())
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis PING 失败：%s", exc)
        return False


# ---------------------------------------------------------------------------
# 1. 单会话生成锁（gen:{uid}:{cid}，NX EX 200 + Lua 验值删锁，Fail-Open）
# ---------------------------------------------------------------------------


async def acquire_gen_lock(user_id: int, conv_id: str, ttl: int | None = None) -> tuple[bool, str | None, bool]:
    """尝试获取单会话生成锁。

    返回 `(acquired, token, redis_ok)`：
    - `(True, token, True)`：Redis 成功加锁；
    - `(False, None, True)`：同一会话正由某实例生成中；
    - `(True, None, False)`：Redis 故障，触发 Fail-Open 放行（调用方可叠加密集进程内兜底）。
    """
    token = uuid.uuid4().hex
    key = _key("gen", int(user_id), conv_id)
    effective_ttl = settings.chat_gen_lock_ttl_seconds if ttl is None else ttl
    try:
        acquired = bool(await get_redis().set(key, token, nx=True, ex=max(30, int(effective_ttl))))
        return (acquired, token if acquired else None, True)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis 单会话生成锁不可用，触发 Fail-Open user=%s conv=%s err=%s", user_id, conv_id, exc)
        return (True, None, False)


async def release_gen_lock(user_id: int, conv_id: str, token: str | None) -> None:
    if not token:
        return
    key = _key("gen", int(user_id), conv_id)
    try:
        await get_redis().eval(_LUA_RELEASE_LOCK, 1, key, token)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis 释放生成锁失败（等待 TTL 自动过期）user=%s conv=%s err=%s", user_id, conv_id, exc)


# ---------------------------------------------------------------------------
# 2. 增量脏用户队列（dirty_users ZSET + dirty_ver:{uid} 7d，配 MySQL 30 分钟扫漏）
# ---------------------------------------------------------------------------


async def enqueue_dirty_user(user_id: int, ready_at: float, *, bump_ver: bool = True) -> bool:
    """将用户登记到 Redis 脏队列；Redis 不可用时 Fail-Open（30 分钟 MySQL 扫漏兜底）。"""
    uid = int(user_id)
    if uid <= 0:
        return False
    zset_key = _key("dirty_users")
    ver_key = _key("dirty_ver", uid)
    try:
        r = get_redis()
        if bump_ver:
            await r.eval(
                _LUA_ENQUEUE_DIRTY,
                2,
                zset_key,
                ver_key,
                str(uid),
                f"{float(ready_at):.3f}",
                str(DIRTY_VER_TTL_SECONDS),
            )
        else:
            await r.zadd(zset_key, {str(uid): float(ready_at)}, lt=True)
        return True
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis 入脏队列失败（将由 30 分钟 MySQL 扫漏兜底）user=%s err=%s", uid, exc)
        return False


async def get_dirty_user_ver(user_id: int) -> str:
    """读取当前用户 dirty_ver 快照（Fail-Closed）。"""
    try:
        val = await get_redis().get(_key("dirty_ver", int(user_id)))
        return str(val or "0")
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 读取 dirty_ver 失败：{exc}") from exc


async def get_ready_dirty_users(max_score: float, *, limit: int = 500) -> list[int]:
    """拉取已到期的脏用户列表（Fail-Closed）。"""
    try:
        raw = await get_redis().zrangebyscore(
            _key("dirty_users"),
            min="-inf",
            max=float(max_score),
            start=0,
            num=max(1, int(limit)),
        )
        return [int(item) for item in raw if str(item).isdigit()]
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 读取 dirty_users 失败：{exc}") from exc


async def get_dirty_users_map() -> dict[int, float]:
    """返回当前 Redis 脏队列完整映射 `{user_id: ready_at}`（供监控与单测使用）。"""
    try:
        rows = await get_redis().zrange(_key("dirty_users"), 0, -1, withscores=True)
        return {int(member): float(score) for member, score in rows if str(member).isdigit()}
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 读取 dirty_users 映射失败：{exc}") from exc


async def finalize_dirty_user(
    user_id: int,
    *,
    ver_before: str,
    next_ts: float | None,
    fresh_ready_ts: float,
) -> None:
    """Worker 单用户收尾无竞态更新脏队列：仅 dirty_ver == ver_before 才 ZREM。"""
    uid = int(user_id)
    zset_key = _key("dirty_users")
    ver_key = _key("dirty_ver", uid)
    try:
        r = get_redis()
        if next_ts is None:
            await r.eval(
                _LUA_FINALIZE_DIRTY_CLEAR,
                2,
                zset_key,
                ver_key,
                str(uid),
                str(ver_before),
                f"{float(fresh_ready_ts):.3f}",
            )
        else:
            await r.eval(
                _LUA_FINALIZE_DIRTY_RESCHEDULE,
                2,
                zset_key,
                ver_key,
                str(uid),
                str(ver_before),
                f"{float(next_ts):.3f}",
                f"{float(fresh_ready_ts):.3f}",
            )
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis Worker 收尾更新脏队列失败 user=%s err=%s", uid, exc)


# ---------------------------------------------------------------------------
# 3. 后台 Worker 分布式锁与每日配额（Fail-Closed）
# ---------------------------------------------------------------------------


async def acquire_worker_lock(user_id: int, ttl: int = 70) -> str | None:
    """多实例后台单用户互斥锁（NX EX 70）；Redis 故障抛 RedisUnavailableError（Fail-Closed）。"""
    token = uuid.uuid4().hex
    key = _key("worker", "lock", int(user_id))
    try:
        ok = bool(await get_redis().set(key, token, nx=True, ex=max(10, int(ttl))))
        return token if ok else None
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 获取 worker 锁失败：{exc}") from exc


async def release_worker_lock(user_id: int, token: str | None) -> None:
    if not token:
        return
    try:
        await get_redis().eval(_LUA_RELEASE_LOCK, 1, _key("worker", "lock", int(user_id)), token)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis 释放 worker 锁失败 user=%s err=%s", user_id, exc)


async def acquire_daily_sweep_lock(ttl: int = 3600) -> str | None:
    """每日冷扫/清理集群单活锁（Fail-Closed）。"""
    token = uuid.uuid4().hex
    try:
        ok = bool(await get_redis().set(_key("worker", "daily_sweep_lock"), token, nx=True, ex=max(30, int(ttl))))
        return token if ok else None
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 获取 daily_sweep 锁失败：{exc}") from exc


async def release_daily_sweep_lock(token: str | None) -> None:
    if not token:
        return
    try:
        await get_redis().eval(_LUA_RELEASE_LOCK, 1, _key("worker", "daily_sweep_lock"), token)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis 释放 daily_sweep 锁失败 err=%s", exc)


async def get_daily_quota(kind: str, user_id: int, yyyymmdd: str) -> int:
    """读取后台每日提取/整合配额计数（quota:{s1|s2}:{uid}:{yyyyMMdd}，Fail-Closed）。"""
    clean_day = yyyymmdd.replace("-", "")[:8]
    try:
        val = await get_redis().get(_key("quota", kind, int(user_id), clean_day))
        return int(val or 0)
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 读取配额失败：{exc}") from exc


async def incr_daily_quota(kind: str, user_id: int, yyyymmdd: str) -> int:
    """递增后台每日配额计数（Fail-Closed）。"""
    clean_day = yyyymmdd.replace("-", "")[:8]
    try:
        res = await get_redis().eval(
            _LUA_INCR_QUOTA,
            1,
            _key("quota", kind, int(user_id), clean_day),
            str(QUOTA_TTL_SECONDS),
        )
        return int(res)
    except (RedisError, OSError, TimeoutError) as exc:
        raise RedisUnavailableError(f"Redis 递增配额失败：{exc}") from exc


# ---------------------------------------------------------------------------
# 4. 开场脉搏防连点短缓存（pulse:{uid}，仅 3s TTL，Fail-Open）
# ---------------------------------------------------------------------------


async def get_pulse_cache(user_id: int) -> dict[str, Any] | None:
    try:
        raw = await get_redis().get(_key("pulse", int(user_id)))
        if not raw:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (RedisError, OSError, TimeoutError, ValueError):
        return None


async def set_pulse_cache(user_id: int, payload: dict[str, Any], ttl: int | None = None) -> None:
    sec = max(1, int(ttl if ttl is not None else settings.pulse_cache_ttl_seconds))
    try:
        await get_redis().setex(
            _key("pulse", int(user_id)),
            sec,
            json.dumps(payload, ensure_ascii=False),
        )
    except (RedisError, OSError, TimeoutError, TypeError):
        pass
