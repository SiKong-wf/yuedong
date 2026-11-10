"""知识库检索接口：让 MCP 与 Coordinator 经 Memory Service 访问 knowledge_chunk。

在架构中的角色：多 Agent 拆分后数据库归 Memory Service 独占，MCP Server 不再持有数据库
连接与向量化模型，只把 search_knowledge 作为代理转发到这里；知识库入库同样由 Memory
Service 启动时完成，保证只有一处写 knowledge_chunk。

被谁调用：Coordinator 的 app/memory_service_client.py（后续任务）与 app/tools.py 的
search_knowledge（MCP 工具代理）。
依赖：app.rag.rag_service（切块、向量化与 HNSW 检索）、services.common.auth。
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.rag import rag_service
from services.common.auth import require_internal_token

router = APIRouter(prefix="/internal/knowledge", tags=["knowledge"])


class KnowledgeSearchRequest(BaseModel):
    """知识库检索入参：query 必填，topK 控制在 1~20（rag_service 内部也会再夹一次）。"""

    query: str = Field(min_length=1, max_length=500)
    topK: int = Field(default=4, ge=1, le=20)


@router.post("/search")
async def search_knowledge(
        body: KnowledgeSearchRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """语义检索知识库，返回 {"chunks": [{content, source, distance}, ...]}。

    只用距离排序、不做阈值过滤：由调用方（模型）自行判断片段相关性；空白查询在
    rag_service 内直接返回空列表。
    """
    chunks = await rag_service.search(body.query, top_k=body.topK)
    return {"chunks": chunks}
