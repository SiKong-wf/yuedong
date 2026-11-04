import json
from typing import Any

from openai import AsyncOpenAI

from .config import settings
from .tools import TOOLS, ToolContext, execute_tool


class AgentError(RuntimeError):
    pass


SYSTEM_PROMPT = """你是「悦动」运动打卡平台的 AI 运动教练。

规则：
1. 涉及用户的积分、排名、运动记录、商品时，必须先调用工具查询，不能凭空编造。
2. 工具返回为空或失败时，如实说明，不要用常识补造用户数据。
3. 训练建议可以结合知识库，但必须说明依据；涉及伤病、疾病时建议咨询专业人士。
4. 回答简洁、具体，先给结论，再给数据依据。
5. 不要调用不存在的工具，不要执行写操作。
"""


async def run_agent(message: str, token: str) -> dict[str, Any]:
    if not settings.deepseek_api_key:
        raise AgentError("未配置 DEEPSEEK_API_KEY，请在 agent/.env 中填写")

    client = AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=settings.request_timeout,
    )
    ctx = ToolContext(token=token)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": message},
    ]
    steps: list[dict[str, Any]] = []

    for _ in range(max(1, settings.agent_max_steps)):
        response = await client.chat.completions.create(
            model=settings.deepseek_model,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            temperature=0.2,
        )
        assistant = response.choices[0].message
        if not assistant.tool_calls:
            return {
                "answer": assistant.content or "暂时没有得到有效回答。",
                "steps": steps,
            }

        messages.append({
            "role": "assistant",
            "content": assistant.content or "",
            "tool_calls": [
                {
                    "id": tool_call.id,
                    "type": "function",
                    "function": {
                        "name": tool_call.function.name,
                        "arguments": tool_call.function.arguments,
                    },
                }
                for tool_call in assistant.tool_calls
            ],
        })

        for tool_call in assistant.tool_calls:
            name = tool_call.function.name
            try:
                arguments = json.loads(tool_call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}
            result = await execute_tool(name, arguments, ctx)
            steps.append({"tool": name, "arguments": arguments, "result": result})
            messages.append({
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": result,
            })

    return {
        "answer": "这个问题需要多个步骤处理，已达到最大工具调用次数。请把问题拆小一点再试。",
        "steps": steps,
    }
