"""知识库重建脚本：强制清空并重新切块、向量化 knowledge/*.md。

用途：修改知识库文档后手动执行 `python scripts/ingest.py`，无需重启 MCP Server。
依赖：app.rag.rag_service（复用同一套切块与向量化逻辑）。
"""

import asyncio
import sys
from pathlib import Path

# 允许以脚本方式直接运行：把 agent/ 根目录加入 sys.path 才能 import app
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag import rag_service


async def main() -> None:
    """force=True 强制重建，打印实际写入的切块数量。"""
    count = await rag_service.ingest(force=True)
    print(f"ingested {count} chunks")


if __name__ == "__main__":
    asyncio.run(main())
