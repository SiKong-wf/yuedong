"""General Expert 服务入口（8096）。

只提供内部问答与健康检查；不连接数据库，不调用 MCP。
"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token
from services.common.observability import install_observability

from .api import router

app = FastAPI(title="yuedong-general-expert", version="0.1.0")
# 统一挂载 /health、/ready、/internal/metrics 与请求追踪、请求计数中间件
install_observability(app, "general")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """进程存活检查；LLM 不可用时由 /internal/answer 内部降级。"""
    return {"status": "UP", "service": "general"}
