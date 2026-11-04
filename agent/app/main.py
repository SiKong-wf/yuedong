import logging

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .agent import AgentError, run_agent
from .config import settings
from .rag import rag_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="悦动 AI 运动教练", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None


@app.on_event("startup")
def startup() -> None:
    try:
        count = rag_service.ingest()
        logger.info("RAG knowledge chunks: %s", count)
    except Exception as exc:
        logger.exception("RAG 初始化失败：%s", exc)


@app.get("/agent/health")
def health() -> dict:
    return {
        "status": "UP",
        "model": settings.deepseek_model,
        "llm_configured": bool(settings.deepseek_api_key),
        "knowledge_chunks": rag_service.collection.count(),
    }


@app.post("/agent/chat")
async def chat(
        request: ChatRequest,
        authorization: str | None = Header(default=None),
) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少登录 token")
    try:
        result = await run_agent(request.message, authorization[7:])
        result["conversation_id"] = request.conversation_id
        return result
    except AgentError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Agent 调用失败")
        raise HTTPException(status_code=500, detail=f"Agent 调用失败：{exc}") from exc
