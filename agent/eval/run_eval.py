"""工具调用评测脚本：按 questions.json 逐题跑 Agent，校验是否命中期望工具。

用途：回归验证“该查数据时确实调用了工具”，而不是模型凭空回答。需要业务网关与
MCP Server 已启动，并用测试账号登录拿 token。

依赖：app.agent.run_agent、本目录 questions.json；结果写入同目录 result.json。
"""

import asyncio
import json
import sys
from pathlib import Path

import httpx

# 允许以脚本方式直接运行
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import run_agent


async def main() -> None:
    """登录测试账号、逐题执行并输出通过率，明细落盘到 result.json。"""
    login = httpx.post(
        "http://127.0.0.1:8080/api/auth/login",
        json={"username": "user", "password": "user123"},
        timeout=10,
    ).json()
    token = login["data"]["token"]
    questions = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
    results = []
    for case in questions:
        result = await run_agent(case["question"], token)
        tools = [step["tool"] for step in result.get("steps", [])]
        # 判定标准放宽为“期望工具任一被调用”，不限制调用顺序和额外工具
        ok = any(tool in tools for tool in case["expect_tools"])
        results.append({
            "id": case["id"],
            "expected": case["expect_tools"],
            "actual": tools,
            "passed": ok,
            "answer": result.get("answer", "")[:180],
        })
        print(("PASS" if ok else "FAIL"), case["id"], "tools=", tools)
    passed = sum(1 for item in results if item["passed"])
    print(f"\n{passed}/{len(results)} passed")
    Path(__file__).with_name("result.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    asyncio.run(main())
