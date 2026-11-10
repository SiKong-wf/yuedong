"""Data Expert 服务入口（8093）。

只提供内部查询与健康检查；不连接 yuedong_agent 数据库，不保存会话。
"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token
from services.common.observability import install_observability

from .api import router

app = FastAPI(title="yuedong-data-expert", version="0.1.0")
# 统一挂载 /health、/ready、/internal/metrics 与请求追踪、请求计数中间件
install_observability(app, "data")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """进程存活检查；MCP/LLM 的实际可用性在查询失败时按业务结果降级。"""
    return {"status": "UP", "service": "data"}
