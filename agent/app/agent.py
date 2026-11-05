import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

from openai import AsyncOpenAI

from .config import settings
from .mcp_client import call_tool, list_openai_tools, open_session


class AgentError(RuntimeError):
    pass


SYSTEM_PROMPT = """你是「悦动」运动打卡平台的 AI 运动教练。

规则：
1. 涉及用户的积分、排名、运动记录、商品时，必须先调用工具查询，不能凭空编造。
2. 工具返回为空或失败时，如实说明，不要用常识补造用户数据。
3. 训练建议可以结合知识库，但必须说明依据；涉及伤病、疾病时建议咨询专业人士。
4. 回答简洁、具体，先给结论，再给数据依据。
5. 不要调用不存在的工具，不要执行写操作。
6. 系统会自动从对话中提炼稳定信息作为长期记忆；用户说“请记住”时，可以确认会记住，不要声称没有长期记忆能力。
7. 上下文中可能包含系统检索到的“已知用户信息”或“会话摘要”。可以使用，但必须以用户当前说法为准；不要主动暴露记忆存储细节。
8. 如果本轮没有收到用户记忆块，就说明本次没有可用信息，不要编造记忆。
"""


def _client() -> AsyncOpenAI:
    if not settings.deepseek_api_key:
        raise AgentError("未配置 DEEPSEEK_API_KEY，请在 agent/.env 中填写")
    return AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )


async def stream_agent(
        message: str,
        token: str,
        history: list[dict[str, Any]] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """执行带工具调用的 Agent 循环，并以事件流的形式产出结果。

    工具由独立的 MCP Server 提供，Agent 只负责 LLM 编排。

    事件类型：
    - start: 开始
    - delta: 回答文本增量
    - tool: 即将调用工具
    - done: 结束，携带完整回答和全部工具步骤
    - error: 失败
    """
    client = _client()

    async with AsyncExitStack() as stack:
        try:
            session = await open_session(stack, token)
            tools = await list_openai_tools(session)
        except Exception as exc:
            raise AgentError(f"MCP 工具服务不可用（{settings.mcp_url}）：{exc}") from exc

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *(history or []),
            {"role": "user", "content": message},
        ]
        steps: list[dict[str, Any]] = []

        yield {"event": "start", "data": {"model": settings.deepseek_model, "tools": len(tools)}}

        for step_index in range(max(1, settings.agent_max_steps)):
            stream = await client.chat.completions.create(
                model=settings.deepseek_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=0.2,
                stream=True,
            )

            content_parts: list[str] = []
            tool_calls: dict[int, dict[str, Any]] = {}

            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    content_parts.append(delta.content)
                    yield {"event": "delta", "data": {"content": delta.content}}
                for call in delta.tool_calls or []:
                    slot = tool_calls.setdefault(
                        call.index,
                        {"id": "", "name": "", "arguments": ""},
                    )
                    if call.id:
                        slot["id"] = call.id
                    if call.function:
                        if call.function.name:
                            slot["name"] = call.function.name
                        if call.function.arguments:
                            slot["arguments"] += call.function.arguments

            if not tool_calls:
                answer = "".join(content_parts).strip() or "暂时没有得到有效回答。"
                yield {"event": "done", "data": {"answer": answer, "steps": steps}}
                return

            ordered = [tool_calls[index] for index in sorted(tool_calls)]
            for index, call in enumerate(ordered):
                if not call["id"]:
                    call["id"] = f"call_{step_index}_{index}"

            messages.append({
                "role": "assistant",
                "content": "".join(content_parts),
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": call["arguments"] or "{}",
                        },
                    }
                    for call in ordered
                ],
            })

            for call in ordered:
                name = call["name"]
                try:
                    arguments = json.loads(call["arguments"] or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                yield {"event": "tool", "data": {"tool": name, "arguments": arguments}}
                try:
                    result = await call_tool(session, name, arguments)
                except Exception as exc:
                    result = json.dumps(
                        {"error": f"MCP 工具调用失败：{exc}"},
                        ensure_ascii=False,
                    )
                steps.append({"tool": name, "arguments": arguments, "result": result})
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": result,
                })

        yield {
            "event": "done",
            "data": {
                "answer": "这个问题需要多个步骤处理，已达到最大工具调用次数。请把问题拆小一点再试。",
                "steps": steps,
            },
        }


async def run_agent(
        message: str,
        token: str,
        history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """非流式入口，内部复用 stream_agent。"""
    result: dict[str, Any] = {"answer": "", "steps": []}
    async for event in stream_agent(message, token, history=history):
        if event["event"] == "done":
            result = event["data"]
    return result
