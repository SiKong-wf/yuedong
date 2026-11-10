"""Training Expert 服务入口（8095）。"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token
from services.common.observability import install_observability

from .api import router

app = FastAPI(title="yuedong-training-expert", version="0.1.0")
# 统一挂载 /health、/ready、/internal/metrics 与请求追踪、请求计数中间件
install_observability(app, "training")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """进程存活检查；实际生成能力由 /internal/plan 的降级路径体现。"""
    return {"status": "UP", "service": "training"}
