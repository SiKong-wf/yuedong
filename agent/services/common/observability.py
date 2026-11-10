"""各服务共用的 health/ready/metrics 与请求上下文中间件。

在架构中的角色：把可观测性做成一个安装函数，各服务只声明服务名与就绪检查，
即可统一获得 /health、/ready、/internal/metrics 与请求 ID 透传、请求计数，
避免每个服务各写一套、口径不一致。

被谁调用：各服务 main.py 与 Coordinator app/main.py。
依赖：services.common.auth、services.common.metrics、services.common.request_context。
"""

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, FastAPI, Request

from services.common.auth import require_internal_token
from services.common.metrics import metrics
from services.common.request_context import request_context_middleware

ReadyCheck = Callable[[], Awaitable[None]]


def observability_router(service: str, ready_check: ReadyCheck | None = None) -> APIRouter:
    """构造可观测性路由：health 只表示进程存活，ready 才执行依赖检查。"""
    router = APIRouter()

    @router.get("/health")
    async def health() -> dict:
        """存活检查：不触达依赖，进程能响应即 UP。"""
        return {"status": "UP", "service": service}

    @router.get("/ready")
    async def ready() -> dict:
        """就绪检查：执行传入的依赖探针，失败时由异常转换为 5xx。"""
        if ready_check is not None:
            await ready_check()
        return {"status": "UP", "service": service}

    @router.get("/internal/metrics")
    async def metrics_endpoint(_: None = Depends(require_internal_token)) -> dict:
        """指标快照：内部接口，需 X-Internal-Token，避免对外泄露运行数据。"""
        return {"service": service, "counters": metrics.snapshot()}

    return router


async def _metrics_middleware(request: Request, call_next):
    """统计全部 HTTP 请求：按服务、方法、状态码聚合到 http_requests_total。"""
    response = await call_next(request)
    metrics.inc("http_requests_total", {
        "service": getattr(request.app.state, "service_name", request.app.title),
        "method": request.method,
        "status": response.status_code,
    })
    return response


def install_observability(
        app: FastAPI,
        service: str,
        ready_check: ReadyCheck | None = None,
) -> None:
    """为应用安装请求上下文、metrics 中间件与观测路由。

    FastAPI/Starlette 后注册的中间件位于外层；先注册请求上下文、后注册 metrics，
    使 metrics 包住请求上下文，统计范围覆盖所有请求。
    """
    app.state.service_name = service
    app.middleware("http")(request_context_middleware)
    app.middleware("http")(_metrics_middleware)
    app.include_router(observability_router(service, ready_check))
