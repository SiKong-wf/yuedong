import asyncio
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import run_agent


async def main() -> None:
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
