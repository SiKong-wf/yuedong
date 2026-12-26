"""无状态 AI 教练服务启动入口（支持 20s 预摘流宽限期 + 60s 在途 SSE 排水）。"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

import uvicorn

from .config import settings
from .runtime import runtime_state

logger = logging.getLogger(__name__)


class GracefulDrainServer(uvicorn.Server):
    """重写 Uvicorn handle_exit：先置 draining=True 令 /agent/health 返 503，等待预摘流宽限期后再停接新连接。"""

    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self._drain_started = False
        self._drain_lock = threading.Lock()

    def handle_exit(self, sig: int, frame: Any) -> None:  # noqa: ANN401
        with self._drain_lock:
            if self._drain_started:
                # 二次信号立即进入原生退出
                super().handle_exit(sig, frame)
                return
            self._drain_started = True

        runtime_state.begin_drain()
        grace = max(0.0, float(settings.shutdown_pre_drain_seconds))
        if grace <= 0.0:
            super().handle_exit(sig, frame)
            return

        logger.info("预摘流宽限期开始（%.1fs），期间 /agent/health 持续返回 503 供 Nginx/K8s 摘除实例", grace)

        def _delayed_exit() -> None:
            time.sleep(grace)
            logger.info("预摘流宽限期结束，停止接收新连接并等待在途 SSE 收尾（≤%.1fs）", settings.shutdown_stream_drain_timeout_seconds)
            super(GracefulDrainServer, self).handle_exit(sig, frame)

        threading.Thread(target=_delayed_exit, name="coach-pre-drain", daemon=True).start()


def main() -> None:
    host = os.getenv("COACH_HOST", "0.0.0.0")
    port = int(os.getenv("COACH_PORT", "8090"))
    drain_timeout = max(5, int(settings.shutdown_stream_drain_timeout_seconds))
    config = uvicorn.Config(
        "app.main:app",
        host=host,
        port=port,
        timeout_graceful_shutdown=drain_timeout,
        log_level=os.getenv("COACH_LOG_LEVEL", "info"),
    )
    server = GracefulDrainServer(config)
    server.run()


if __name__ == "__main__":
    main()
