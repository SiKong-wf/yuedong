"""多 Agent vs 单 Agent 小规模基准：延迟、专家调用数、回答长度。

真实调用 DeepSeek（deepseek-flash）；不做 token 账单读取，成本只给“调用次数/字符数”
代理，避免把估算写成真实账单。多 Agent 通过 Compose Coordinator 18090 的 SSE 调用，
单 Agent 直接调用本地 app.agent.run_agent（需要本地 MCP 8091 与 Java Gateway 8080）。
"""

import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import run_agent

COORDINATOR = os.getenv("COORDINATOR_URL", "http://127.0.0.1:8090")
USER_ID = "2"
QUESTIONS = [
    ("q1", "跑步有什么好处", "general"),
    ("q2", "运动后怎么补水", "general"),
    ("q3", "睡眠对恢复重要吗", "general"),
    ("q4", "膝盖疼还能跑步吗", "safety"),
    ("q5", "腰疼可以做深蹲吗", "safety"),
    ("q6", "我今天多少积分", "data"),
    ("q7", "我的当前排名", "data"),
    ("q8", "给我安排一周低冲击训练", "training"),
]


def _login() -> str:
    response = httpx.post(
        "http://127.0.0.1:8080/api/auth/login",
        json={"username": "user", "password": "user123"},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()["data"]["token"]


async def _single(question: str, token: str) -> dict:
    started = time.perf_counter()
    result = await run_agent(question, token)
    latency = time.perf_counter() - started
    steps = result.get("steps") or []
    usage = result.get("usage") or {}
    return {
        "latency_s": round(latency, 3),
        "answer": result.get("answer", ""),
        "answer_chars": len(result.get("answer", "")),
        "steps": len(steps),
        "proxy_llm_calls": 1 + len(steps),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "total_tokens": usage.get("total_tokens", 0),
    }


async def _multi(question: str, token: str) -> dict:
    payload = {"message": question}
    headers = {
        "Authorization": f"Bearer {token}",
        "X-User-Id": USER_ID,
    }
    started = time.perf_counter()
    events = []
    async with httpx.AsyncClient(timeout=120) as client:
        async with client.stream(
            "POST", f"{COORDINATOR}/agent/chat/stream", json=payload, headers=headers,
        ) as response:
            if response.status_code != 200:
                body = await response.aread()
                raise RuntimeError(f"Coordinator {response.status_code}: {body[:300]!r}")
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    events.append({"event": line[7:].strip(), "data": ""})
                elif line.startswith("data: ") and events:
                    events[-1]["data"] += line[6:]
    latency = time.perf_counter() - started
    done = next((item for item in reversed(events) if item["event"] == "done"), None)
    if done is None:
        raise RuntimeError(f"没有 done 事件：{[item['event'] for item in events]}")
    data = json.loads(done["data"])
    statuses = data.get("expert_statuses") or []
    usage = data.get("usage") or {}
    conversation_id = data.get("conversation_id")
    if conversation_id:
        try:
            await httpx.AsyncClient(timeout=10).delete(
                f"{COORDINATOR}/agent/conversations/{conversation_id}",
                headers={"X-User-Id": USER_ID},
            )
        except httpx.HTTPError:
            pass
    return {
        "latency_s": round(latency, 3),
        "answer": data.get("answer", ""),
        "answer_chars": len(data.get("answer", "")),
        "route": data.get("route"),
        "experts": [item.get("agent") for item in statuses],
        "proxy_llm_calls": len(statuses),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "total_tokens": usage.get("total_tokens", 0),
    }


async def main() -> None:
    token = _login()
    # 预热一次，避免把首次 MCP/容器连接时间算进样本
    await _single("你好", token)
    await _multi("你好", token)

    rows = []
    for case_id, question, category in QUESTIONS:
        single = await _single(question, token)
        multi = await _multi(question, token)
        row = {
            "id": case_id,
            "question": question,
            "category": category,
            "single": single,
            "multi": multi,
            "latency_ratio": round(multi["latency_s"] / single["latency_s"], 2)
            if single["latency_s"] else None,
        }
        rows.append(row)
        print(
            case_id,
            category,
            "single", single["latency_s"], "multi", multi["latency_s"],
            "ratio", row["latency_ratio"], "route", multi.get("route"),
        )

    path = Path(__file__).with_name("benchmark_result.json")
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    single_latency = [row["single"]["latency_s"] for row in rows]
    multi_latency = [row["multi"]["latency_s"] for row in rows]
    print("\nSUMMARY")
    print(
        "single median/p95:", round(statistics.median(single_latency), 2),
        round(max(single_latency), 2),
    )
    print(
        "multi  median/p95:", round(statistics.median(multi_latency), 2),
        round(max(multi_latency), 2),
    )
    print(
        "proxy calls total single/multi:",
        sum(row["single"]["proxy_llm_calls"] for row in rows),
        sum(row["multi"]["proxy_llm_calls"] for row in rows),
    )
    print(
        "tokens total single/multi:",
        sum(row["single"]["total_tokens"] for row in rows),
        sum(row["multi"]["total_tokens"] for row in rows),
    )
    print(
        "tokens prompt+completion single:",
        sum(row["single"]["prompt_tokens"] for row in rows),
        sum(row["single"]["completion_tokens"] for row in rows),
    )
    print(
        "tokens prompt+completion multi:",
        sum(row["multi"]["prompt_tokens"] for row in rows),
        sum(row["multi"]["completion_tokens"] for row in rows),
    )
    print("detail:", path)


if __name__ == "__main__":
    asyncio.run(main())
