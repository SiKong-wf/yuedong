"""Safety Expert 服务入口（8094）。"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token

from .api import router

app = FastAPI(title="yuedong-safety-expert", version="0.1.0")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """进程存活检查；实际评估能力由 /internal/review 的失败降级体现。"""
    return {"status": "UP", "service": "safety"}
