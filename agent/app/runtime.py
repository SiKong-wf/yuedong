"""进程运行态与优雅停机排水协调器。

停机时序：
1. 收到 SIGTERM/SIGINT -> `begin_drain()` 置 `draining=True`，`/agent/health` 立即返回 HTTP 503；
2. 预摘流宽限期（默认 20s）：让 Nginx / K8s ReadinessProbe 摘除实例，期间仍保活健康端点与在途连接；
3. 等待全部在途 SSE/Chat 流收尾（`wait_for_streams`，默认 ≤60s）；
4. 依次关闭后台 Worker、LLM/Gateway HTTP 连接池、Redis 连接池、MySQL 连接池。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)


class RuntimeState:
    def __init__(self) -> None:
        self.draining: bool = False
        self._active_streams: int = 0
        self._zero_event: asyncio.Event | None = None
        self._zero_loop: asyncio.AbstractEventLoop | None = None

    @property
    def active_streams(self) -> int:
        return self._active_streams

    def _get_event(self) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        if self._zero_event is None or self._zero_loop is not loop:
            self._zero_event = asyncio.Event()
            self._zero_loop = loop
            if self._active_streams == 0:
                self._zero_event.set()
        return self._zero_event

    def reset(self) -> None:
        self.draining = False
        self._active_streams = 0
        self._zero_event = None
        self._zero_loop = None

    def begin_drain(self) -> None:
        if not self.draining:
            self.draining = True
            logger.info("收到停机信号：进入优雅排水状态（draining=True，/agent/health 立即返回 503）")

    @asynccontextmanager
    async def track_stream(self) -> AsyncIterator[None]:
        ev = self._get_event()
        self._active_streams += 1
        ev.clear()
        try:
            yield
        finally:
            self._active_streams = max(0, self._active_streams - 1)
            if self._active_streams == 0:
                ev.set()

    async def wait_for_streams(self, timeout_seconds: float) -> bool:
        """等待全部在途 SSE 流结束；全部收尾返回 True，超时返回 False。"""
        if self._active_streams <= 0:
            return True
        ev = self._get_event()
        try:
            await asyncio.wait_for(ev.wait(), timeout=max(0.05, float(timeout_seconds)))
            return True
        except asyncio.TimeoutError:
            logger.warning(
                "优雅停机等待在途 SSE 超时（timeout=%ss，剩余 active_streams=%s），继续强制关池",
                timeout_seconds,
                self._active_streams,
            )
            return False


runtime_state = RuntimeState()
