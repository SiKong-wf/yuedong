"""LLM 编排层：调用 DeepSeek（OpenAI 兼容接口）并驱动 MCP 工具调用循环。

在架构中的角色：只负责“想”和“调用工具”，不直接访问业务数据库；所有用户数据都来自
MCP Server 的只读工具，用户 token 通过 MCP 会话透传，不放进提示词，也不进入模型上下文。

被谁调用：chat_service.chat_events（流式）与 run_chat（非流式汇总）。
依赖：config.settings、mcp_client.open_session/list_openai_tools/call_tool。
"""

import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

from openai import AsyncOpenAI

from .config import settings
from .mcp_client import call_tool, list_openai_tools, open_session


class AgentError(RuntimeError):
    """Agent 层可预期的失败（未配置 key、MCP 不可用等），由 API 层转 503。"""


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
    """创建 DeepSeek 客户端；每次调用新建，避免长连接在事件循环切换后失效。"""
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
        system_prompt: str = SYSTEM_PROMPT,
        allowed_tools: set[str] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """执行带工具调用的 Agent 循环，并以事件流的形式产出结果。

    工具由独立的 MCP Server 提供，Agent 只负责 LLM 编排。

    事件类型：
    - start: 开始
    - delta: 回答文本增量
    - tool: 即将调用工具
    - done: 结束，携带完整回答和全部工具步骤
    - error: 失败

    参数：
        message: 本轮用户输入。
        token: 用户登录 token，仅用于建立 MCP 会话，不会被写进 messages。
        history: 上下文构建结果（记忆/摘要/最近消息），直接拼在 system 之后。
        system_prompt: 系统提示词，默认使用单 Agent 教练提示，专家服务可传入自己的提示词。
        allowed_tools: 工具白名单；None 表示暴露全部工具，Data Expert 用它排除知识库工具。
    """
    client = _client()

    async with AsyncExitStack() as stack:
        try:
            session = await open_session(stack, token)
            tools = await list_openai_tools(session, allowed_tools)
        except Exception as exc:
            # MCP 不可用时整个 Agent 无法凭空回答用户数据，直接失败而不是编造
            raise AgentError(f"MCP 工具服务不可用（{settings.mcp_url}）：{exc}") from exc

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *(history or []),
            {"role": "user", "content": message},
        ]
        steps: list[dict[str, Any]] = []
        # 累计所有 LLM 轮次的 usage，供评测/成本统计；provider 不返回时保持 0
        usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

        yield {"event": "start", "data": {"model": settings.deepseek_model, "tools": len(tools)}}

        # 多轮 tool_calls 循环：每轮要么直接给出答案，要么调用工具后把结果回灌再问一次
        for step_index in range(max(1, settings.agent_max_steps)):
            stream = await client.chat.completions.create(
                model=settings.deepseek_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=0.2,
                stream=True,
                stream_options={"include_usage": True},
            )

            content_parts: list[str] = []
            tool_calls: dict[int, dict[str, Any]] = {}

            async for chunk in stream:
                # 最后一个 chunk 通常只有 usage、没有 choices；必须先累计再跳过
                if getattr(chunk, "usage", None) is not None:
                    for key in usage_total:
                        value = getattr(chunk.usage, key, None)
                        if isinstance(value, int):
                            usage_total[key] += value
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    content_parts.append(delta.content)
                    yield {"event": "delta", "data": {"content": delta.content}}
                # 流式返回的 tool_calls 按 index 分片到达，需要累积 id/name/arguments 片段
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
                # 没有工具调用即视为最终回答，空内容也给一个兜底文案
                answer = "".join(content_parts).strip() or "暂时没有得到有效回答。"
                yield {
                    "event": "done",
                    "data": {"answer": answer, "steps": steps, "usage": usage_total},
                }
                return

            ordered = [tool_calls[index] for index in sorted(tool_calls)]
            for index, call in enumerate(ordered):
                # 少数兼容实现不回传 id，这里补一个稳定 id 以便对齐 tool 消息
                if not call["id"]:
                    call["id"] = f"call_{step_index}_{index}"

            # 必须先回填 assistant 的 tool_calls 消息，否则后续 tool 消息会被接口拒绝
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
                    # 模型偶发给出非法 JSON，按空参数调用，让工具自己报参数错误
                    arguments = {}
                yield {"event": "tool", "data": {"tool": name, "arguments": arguments}}
                try:
                    result = await call_tool(session, name, arguments)
                except Exception as exc:
                    # 工具失败包装成 JSON error 回灌给模型，由模型向用户如实说明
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

        # 达到步数上限仍未收敛：返回已执行步骤提示用户拆解问题
        yield {
            "event": "done",
            "data": {
                "answer": "这个问题需要多个步骤处理，已达到最大工具调用次数。请把问题拆小一点再试。",
                "steps": steps,
                "usage": usage_total,
            },
        }


async def run_agent(
        message: str,
        token: str,
        history: list[dict[str, Any]] | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        allowed_tools: set[str] | None = None,
) -> dict[str, Any]:
    """非流式入口，内部复用 stream_agent。

    返回 {"answer": str, "steps": list}，供脚本和评测直接调用。
    """
    result: dict[str, Any] = {"answer": "", "steps": []}
    # 只取收尾的 done 事件，中间的 delta/tool 对非流式调用方无意义
    async for event in stream_agent(
            message,
            token,
            history=history,
            system_prompt=system_prompt,
            allowed_tools=allowed_tools,
    ):
        if event["event"] == "done":
            result = event["data"]
    return result
