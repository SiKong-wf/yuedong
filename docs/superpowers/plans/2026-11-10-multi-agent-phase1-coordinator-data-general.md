# Phase 1：Coordinator 路由 + Data Expert + General Expert 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 Phase 0 的 Memory Service 边界之上，加入规则/LLM 路由、独立 Data Expert（8093）与 General Expert（8096），让数据问题走 Data、一般问题走 General，Safety/Training 暂由单 Agent 兜底，并保持 `/agent/**` 与前端兼容。

**Architecture:** Coordinator 仍负责租约、上下文、SSE 与最终落库；它先路由，再经内部 HTTP 调用 Data/General，专家返回结构化结果；专家失败或 Safety/Training 路由回退到现有单 Agent。Data Expert 复用 MCP 只读工具并按白名单过滤，General Expert 只做通用问答且不访问业务工具。Memory Service 仍是唯一数据库所有者。

**Tech Stack:** Python 3.11、FastAPI、httpx、OpenAI 兼容接口、MCP Python SDK、pytest/pytest-asyncio、uv。

---

## 文件结构与职责

| 文件 | 职责 |
|---|---|
| `agent/app/llm.py` | 通用非流式 JSON LLM 调用，供记忆/路由/General 共用 |
| `agent/app/memory/llm.py` | 兼容层，保留 `MemoryLLMError`/`chat_json`/`parse_json` 旧导入 |
| `agent/app/routing.py` | 规则路由 + LLM 路由兜底，返回 `RouteDecision` |
| `agent/app/expert_client.py` | Coordinator 访问 Data/General 的内部 HTTP 客户端 |
| `agent/app/chat_service.py` | 路由后的编排、专家调用、legacy 回退、SSE 事件与落库 |
| `agent/app/agent.py` | 单 Agent 编排；新增可配置 system prompt 与工具白名单 |
| `agent/app/mcp_client.py` | MCP 工具列表按白名单过滤 |
| `agent/services/data/{main,api,expert,schemas}.py` | Data Expert 8093，MCP 只读工具 |
| `agent/services/general/{main,api,expert,schemas}.py` | General Expert 8096，通用问答 |
| `agent/tests/test_llm_json.py` | JSON LLM 兼容层测试 |
| `agent/tests/test_routing.py` | 规则路由、LLM 兜底、失败回退测试 |
| `agent/tests/test_agent_tool_filter.py` | 工具白名单测试 |
| `agent/tests/services/test_data_expert.py` | Data API/专家结果测试 |
| `agent/tests/services/test_general_expert.py` | General API/专家结果测试 |
| `agent/tests/test_expert_client.py` | 专家 HTTP 客户端契约测试 |
| `agent/tests/test_chat_service_memory_client.py` | Phase 0 用例更新 + Phase 1 编排测试 |
| `agent/scripts/phase1_smoke.py` | 只检查健康与会话接口，不调用 LLM |
| `agent/start-agent.bat`、`start-services.bat`、`.env.example`、`README.md` | 启动与文档 |

## 关键契约

- 路由值：`data`、`safety`、`training`、`general`。
- Phase 1 专家链：
  - `data` → Data Expert；
  - `general` → General Expert；
  - `safety`/`training` → legacy 单 Agent 兜底（Phase 2 再接入 Safety/Training）。
- Data 失败（transport/5xx）→ legacy 单 Agent；Data 返回 `available=false` → 直接给部分回答，不编造。
- General 返回 `needsData=true` → 最多补调 Data 一次，再调 General 一次；第二次仍需要数据时直接使用第二次回答，不再补调。
- General 返回 `needsSafety=true` → Phase 1 回退 legacy 单 Agent（因为 Safety 尚未上线）。
- SSE 事件顺序：`start` → `route` → `agent_status` → `delta`/`tool`* → `done|error`。
- `done` 事件增加 `route` 与 `expert_statuses`；对外 `/agent/**` 路径不变。

---

### Task 0: 建立 Phase 1 分支并确认基线

**Files:**
- Modify: 无（只创建分支）

- [ ] **Step 1: 从最新 master 建分支**

Run:
```bash
cd C:/Users/86189/Desktop/yuedong/agent
git checkout master
git pull --ff-only
git checkout -b feature/multi-agent-phase1
```

Expected: 创建 `feature/multi-agent-phase1`，工作区干净。

- [ ] **Step 2: 跑基线测试**

Run:
```bash
.venv/Scripts/python.exe -m pytest -q
```

Expected: `78 passed`。

- [ ] **Step 3: 记录启动现状**

Run:
```bash
curl -s http://127.0.0.1:8092/internal/health -H "X-Internal-Token: dev-internal-token"
curl -s http://127.0.0.1:8090/agent/health
```

Expected: Memory `{"status":"UP","service":"memory"}`；Coordinator `{"status":"UP",...,"memory":"UP"}`。若服务未运行，本步可先跳过，Task 8 会统一启动。

---

### Task 1: 抽取通用 JSON LLM 调用层

**Files:**
- Create: `agent/app/llm.py`
- Modify: `agent/app/memory/llm.py`
- Test: `agent/tests/test_llm_json.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/test_llm_json.py`:

```python
"""通用 JSON LLM 工具测试：只测解析与兼容导入，不发真实网络请求。"""

import pytest

from app import llm
from app.memory import llm as memory_llm


def test_parse_json_accepts_fenced_content():
    data = llm.parse_json('```json\n{"route": "data"}\n```')
    assert data == {"route": "data"}


def test_parse_json_accepts_text_around_object():
    data = llm.parse_json('结果如下：{"answer": "你好"} 谢谢')
    assert data == {"answer": "你好"}


def test_parse_json_rejects_non_object():
    with pytest.raises(llm.LLMError):
        llm.parse_json("[1, 2, 3]")


def test_memory_llm_keeps_compatible_imports():
    """记忆模块继续暴露旧名字，避免 extractor/summarizer 的导入路径变化。"""
    assert memory_llm.MemoryLLMError is llm.LLMError
    assert memory_llm.chat_json is llm.chat_json
    assert memory_llm.parse_json is llm.parse_json
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_llm_json.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'app.llm'`。

- [ ] **Step 3: 新建 `app/llm.py`**

```python
"""通用非流式 JSON LLM 调用：记忆抽取、摘要、路由与 General Expert 共用。

在架构中的角色：把“只接受 JSON 的小模型调用”收口到一处，统一 key 校验、超时、
围栏清理和错误类型。对话主链路仍由 app.agent 的流式工具循环负责，两者互不影响。

被谁调用：app/memory/extractor.py、app/memory/summarizer.py、app/routing.py、
services/general/expert.py。
依赖：config.settings、openai SDK。
"""

import json
import re
from typing import Any

from openai import AsyncOpenAI

from .config import settings


class LLMError(RuntimeError):
    """未配置 key、调用失败或模型输出无法解析为 JSON。"""


def client(timeout: float | None = None) -> AsyncOpenAI:
    """创建非流式客户端；未配置 key 时尽早失败。"""
    if not settings.deepseek_api_key:
        raise LLMError("未配置 DEEPSEEK_API_KEY")
    return AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=timeout if timeout is not None else settings.request_timeout,
    )


async def chat_json(
        system: str,
        user: str,
        max_tokens: int = 900,
        timeout: float | None = None,
) -> dict[str, Any]:
    """发起一次 JSON 模式对话并解析结果。

    temperature=0 保证同类请求稳定；timeout 允许路由/General 使用比全局更短的预算。
    异常：LLMError（未配置 key、网络错误、输出非 JSON）。
    """
    response = await client(timeout).chat.completions.create(
        model=settings.deepseek_model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0,
        max_tokens=max_tokens,
    )
    content = response.choices[0].message.content or ""
    return parse_json(content)


def parse_json(content: str) -> dict[str, Any]:
    """从模型输出里截取第一个 JSON 对象。

    兼容 ```json 围栏和前后说明文字；解析失败或顶层不是对象时抛 LLMError。
    """
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise LLMError(f"模型没有返回 JSON：{content[:200]}")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("模型返回的 JSON 不是对象")
    return data
```

- [ ] **Step 4: 把 `app/memory/llm.py` 改为兼容层**

Replace the whole file:

```python
"""记忆模块的 LLM 兼容层。

真正的 JSON 调用已抽到 app/llm.py，供记忆、路由与 General 共用；这里保留原有
`MemoryLLMError` / `chat_json` / `parse_json` 导入，避免 extractor/summarizer 与脚本
的 import 路径发生变化。
"""

from ..llm import LLMError as MemoryLLMError, chat_json, parse_json

__all__ = ["MemoryLLMError", "chat_json", "parse_json"]
```

- [ ] **Step 5: 跑测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_llm_json.py tests -q
```

Expected: 全部通过（新增 4 条，合计 82 条）。

- [ ] **Step 6: 提交**

```bash
git add agent/app/llm.py agent/app/memory/llm.py agent/tests/test_llm_json.py
git commit -m "refactor: 抽取通用 JSON LLM 调用层"
```

---

### Task 2: 规则路由与 LLM 路由兜底

**Files:**
- Create: `agent/app/routing.py`
- Modify: `agent/app/config.py`
- Test: `agent/tests/test_routing.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/test_routing.py`:

```python
"""路由测试：规则优先、LLM 只兜底、LLM 失败回退 general。"""

import pytest

from app import routing


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("我今天多少积分", "data"),
        ("我的排名是多少", "data"),
        ("推荐一些商品", "data"),
        ("我的训练记录", "data"),
        ("这周怎么安排训练", "training"),
        ("给我一个训练计划", "training"),
        ("膝盖疼能不能跑步", "safety"),
        ("我受伤了还能运动吗", "safety"),
    ],
)
def test_rule_route_hits_expected_route(message, expected):
    decision = routing.rule_route(message)
    assert decision is not None
    assert decision.route == expected


def test_rule_route_returns_none_for_unmatched_question():
    assert routing.rule_route("跑步有什么好处") is None


async def test_route_query_uses_llm_only_when_rules_miss(monkeypatch):
    calls: list[str] = []

    async def fake_llm_route(message: str):
        calls.append(message)
        return routing.RouteDecision("general", False, False, "一般问答", "llm")

    decision = await routing.route_query("跑步有什么好处", router=fake_llm_route)

    assert decision.route == "general"
    assert decision.source == "llm"
    assert calls == ["跑步有什么好处"]


async def test_route_query_does_not_call_llm_when_rule_hits(monkeypatch):
    async def fail_router(message: str):
        raise AssertionError("规则命中时不应调用 LLM 路由")

    decision = await routing.route_query("我今天多少积分", router=fail_router)

    assert decision.route == "data"
    assert decision.source == "rule"


async def test_route_query_falls_back_to_general_when_llm_fails(monkeypatch):
    async def broken_router(message: str):
        raise TimeoutError("路由超时")

    decision = await routing.route_query("跑步有什么好处", router=broken_router)

    assert decision.route == "general"
    assert decision.source == "fallback"
    assert "路由失败" in decision.reason


async def test_llm_route_normalizes_training_flags(monkeypatch):
    async def fake_chat_json(system, user, max_tokens=900, timeout=None):
        return {"route": "training", "needs_data": False, "needs_safety": False, "reason": "要计划"}

    monkeypatch.setattr(routing, "chat_json", fake_chat_json)

    decision = await routing.llm_route("帮我提升体能")

    assert decision.route == "training"
    assert decision.needs_data is True
    assert decision.needs_safety is True


async def test_llm_route_rejects_unknown_route(monkeypatch):
    async def fake_chat_json(system, user, max_tokens=900, timeout=None):
        return {"route": "unknown"}

    monkeypatch.setattr(routing, "chat_json", fake_chat_json)

    with pytest.raises(ValueError):
        await routing.llm_route("随便问问")
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_routing.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'app.routing'`。

- [ ] **Step 3: 修改 `app/config.py` 增加路由/专家超时**

在 `request_timeout` 附近加入：

```python
    # 各专家初始超时预算；后续按真实 P95 调整
    router_timeout: float = 5.0
    data_timeout: float = 10.0
    general_timeout: float = 10.0
```

- [ ] **Step 4: 新建 `app/routing.py`**

```python
"""问题路由：规则优先，规则未命中时用 LLM 兜底，失败回退 General。

在架构中的角色：Coordinator 在拿到租约和上下文后先决定走哪条专家链。规则路由零延迟，
覆盖积分/排名/记录/商品、训练计划、伤病安全等高频词；只有规则完全未命中才调用 LLM，
避免每个问题都多一次模型调用。

被谁调用：app/chat_service.py 的 chat_events。
依赖：app.llm.chat_json、config.settings。
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .config import settings
from .llm import chat_json

logger = logging.getLogger(__name__)

ROUTES = frozenset({"data", "safety", "training", "general"})

# 顺序即优先级：数据关键词最具体，训练次之，安全最后；未命中才交给 LLM
DATA_KEYWORDS = ("积分", "排名", "记录", "商品", "优惠券", "订单", "数据", "榜单")
TRAINING_KEYWORDS = ("训练计划", "计划", "训练", "怎么练", "安排", "强度", "动作", "组数", "次数")
SAFETY_KEYWORDS = ("疼", "痛", "伤", "受伤", "风险", "禁忌", "能不能", "可以吗", "安全")


@dataclass(frozen=True)
class RouteDecision:
    """一次路由结果；needs_* 供后续 Safety/Training 链路使用。"""

    route: str
    needs_data: bool
    needs_safety: bool
    reason: str
    source: str

    def event_data(self) -> dict:
        """转成 SSE `route` 事件的数据体。"""
        return {
            "route": self.route,
            "needs_data": self.needs_data,
            "needs_safety": self.needs_safety,
            "reason": self.reason,
            "source": self.source,
        }


ROUTER_SYSTEM = """你是悦动运动平台的请求路由器。把用户问题分到以下之一：
- data：积分、排名、运动记录、商品、优惠券、订单、榜单；
- safety：疼痛、伤病、风险、禁忌、能不能做某动作；
- training：训练计划、怎么练、安排、强度；
- general：寒暄、一般健身知识、平台使用说明、其他。
只输出 JSON：
{"route":"data|safety|training|general","needs_data":true,"needs_safety":false,"reason":"简短原因"}"""


def rule_route(message: str) -> RouteDecision | None:
    """零延迟关键词路由；未命中返回 None。"""
    text = message.lower()
    if any(keyword in text for keyword in DATA_KEYWORDS):
        return RouteDecision("data", False, False, "命中数据查询关键词", "rule")
    if any(keyword in text for keyword in TRAINING_KEYWORDS):
        return RouteDecision("training", True, True, "命中训练计划关键词", "rule")
    if any(keyword in text for keyword in SAFETY_KEYWORDS):
        return RouteDecision("safety", False, True, "命中伤病安全关键词", "rule")
    return None


def _normalize(route: str, needs_data: bool, needs_safety: bool) -> tuple[bool, bool]:
    """按路由修正依赖标记，避免模型给出自相矛盾的组合。"""
    if route == "training":
        return True, True
    if route == "safety":
        return False, True
    if route == "data":
        return False, False
    return needs_data, needs_safety


async def llm_route(message: str) -> RouteDecision:
    """让模型在规则未命中时做一次 JSON 路由；输出非法时抛 ValueError。"""
    data = await chat_json(
        ROUTER_SYSTEM,
        message,
        max_tokens=120,
        timeout=settings.router_timeout,
    )
    route = str(data.get("route") or "").strip().lower()
    if route not in ROUTES:
        raise ValueError(f"未知路由：{route}")
    needs_data = bool(data.get("needs_data"))
    needs_safety = bool(data.get("needs_safety"))
    needs_data, needs_safety = _normalize(route, needs_data, needs_safety)
    reason = str(data.get("reason") or "").strip() or "LLM 路由"
    return RouteDecision(route, needs_data, needs_safety, reason, "llm")


async def route_query(
        message: str,
        router: Callable[[str], Awaitable[RouteDecision]] | None = None,
) -> RouteDecision:
    """先规则、再 LLM；LLM 失败统一回退 general，保证聊天不中断。"""
    decision = rule_route(message)
    if decision is not None:
        return decision
    try:
        return await (router or llm_route)(message)
    except Exception as exc:
        logger.warning("LLM 路由失败，回退 general：%s", exc)
        return RouteDecision("general", False, False, f"路由失败：{exc}", "fallback")
```

- [ ] **Step 5: 运行测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_routing.py -q
```

Expected: 全部通过。

- [ ] **Step 6: 提交**

```bash
git add agent/app/routing.py agent/app/config.py agent/tests/test_routing.py
git commit -m "feat: 增加规则与 LLM 兜底的问题路由"
```

---

### Task 3: 单 Agent 支持自定义提示词与工具白名单

**Files:**
- Modify: `agent/app/mcp_client.py`
- Modify: `agent/app/agent.py`
- Test: `agent/tests/test_agent_tool_filter.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/test_agent_tool_filter.py`:

```python
"""工具白名单测试：Data Expert 只能看到业务只读工具，看不到 search_knowledge。"""

from app import mcp_client


class FakeTool:
    def __init__(self, name: str) -> None:
        self.name = name
        self.description = name
        self.input_schema = {"type": "object", "properties": {}}


class FakeListed:
    def __init__(self, names: list[str]) -> None:
        self.tools = [FakeTool(name) for name in names]


class FakeSession:
    async def list_tools(self):
        return FakeListed(["get_today_points", "get_my_rank", "search_knowledge"])


async def test_list_openai_tools_filters_by_whitelist():
    tools = await mcp_client.list_openai_tools(
        FakeSession(),
        allowed_tools={"get_today_points"},
    )

    assert [tool["function"]["name"] for tool in tools] == ["get_today_points"]


async def test_list_openai_tools_keeps_all_when_whitelist_is_none():
    tools = await mcp_client.list_openai_tools(FakeSession())

    assert len(tools) == 3
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_agent_tool_filter.py -q
```

Expected: FAIL，`list_openai_tools() got an unexpected keyword argument 'allowed_tools'`。

- [ ] **Step 3: 修改 `app/mcp_client.py`**

Change the function signature and add filtering:

```python
async def list_openai_tools(
        session: ClientSession,
        allowed_tools: set[str] | None = None,
) -> list[dict[str, Any]]:
    """把 MCP 工具描述转换成 DeepSeek/OpenAI tools 参数。

    allowed_tools 为 None 时保留全部工具（单 Agent / 兼容旧行为）；否则只保留白名单，
    Data Expert 用它排除 search_knowledge，避免数据专家承担知识库问答。
    """
    listed = await session.list_tools()
    tools: list[dict[str, Any]] = []
    for tool in listed.tools:
        if allowed_tools is not None and tool.name not in allowed_tools:
            continue
        tools.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                "parameters": tool.input_schema or {"type": "object", "properties": {}},
            },
        })
    return tools
```

- [ ] **Step 4: 修改 `app/agent.py` 的两个入口**

`stream_agent` 签名改为：

```python
async def stream_agent(
        message: str,
        token: str,
        history: list[dict[str, Any]] | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        allowed_tools: set[str] | None = None,
) -> AsyncIterator[dict[str, Any]]:
```

在函数内：

```python
        try:
            session = await open_session(stack, token)
            tools = await list_openai_tools(session, allowed_tools)
        except Exception as exc:
            raise AgentError(f"MCP 工具服务不可用（{settings.mcp_url}）：{exc}") from exc

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *(history or []),
            {"role": "user", "content": message},
        ]
```

`run_agent` 同步增加参数并透传：

```python
async def run_agent(
        message: str,
        token: str,
        history: list[dict[str, Any]] | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        allowed_tools: set[str] | None = None,
) -> dict[str, Any]:
    """非流式入口，内部复用 stream_agent。"""
    result: dict[str, Any] = {"answer": "", "steps": []}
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
```

- [ ] **Step 5: 跑测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_agent_tool_filter.py tests -q
```

Expected: 全部通过。

- [ ] **Step 6: 提交**

```bash
git add agent/app/mcp_client.py agent/app/agent.py agent/tests/test_agent_tool_filter.py
git commit -m "feat: 单 Agent 支持工具白名单与自定义提示词"
```

---

### Task 4: Data Expert 服务（8093）

**Files:**
- Create: `agent/services/data/__init__.py`
- Create: `agent/services/data/schemas.py`
- Create: `agent/services/data/expert.py`
- Create: `agent/services/data/api.py`
- Create: `agent/services/data/main.py`
- Test: `agent/tests/services/test_data_expert.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_data_expert.py`:

```python
"""Data Expert 测试：内部鉴权、JWT 透传、工具白名单与失败降级。"""

import pytest
from fastapi.testclient import TestClient

import services.data.api as api_module
import services.data.expert as expert_module
from app.config import settings
from services.data.main import app


@pytest.fixture
def data_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_query_requires_internal_token(data_client):
    response = data_client.post(
        "/internal/query",
        headers={"X-Internal-Token": "wrong", "X-User-Id": "7", "Authorization": "Bearer jwt"},
        json={"query": "我的积分"},
    )
    assert response.status_code == 401


def test_query_requires_user_token(data_client):
    response = data_client.post(
        "/internal/query",
        headers={"X-User-Id": "7"},
        json={"query": "我的积分"},
    )
    assert response.status_code == 401


def test_query_passes_token_and_returns_expert_result(data_client, monkeypatch):
    async def fake_query_data(query, conversation_brief, token):
        assert query == "我的积分"
        assert conversation_brief == "用户: 你好"
        assert token == "jwt"
        return {
            "available": True,
            "summary": "今日运动积分 20，签到积分 5。",
            "facts": [],
            "toolCalls": [{"tool": "get_today_points", "status": "ok"}],
            "latencyMs": 12,
        }

    monkeypatch.setattr(api_module, "query_data", fake_query_data)

    response = data_client.post(
        "/internal/query",
        headers={"X-User-Id": "7", "Authorization": "Bearer jwt"},
        json={"query": "我的积分", "conversationBrief": "用户: 你好"},
    )

    assert response.status_code == 200
    assert response.json()["summary"] == "今日运动积分 20，签到积分 5。"


async def test_expert_uses_business_tool_whitelist(monkeypatch):
    captured: dict = {}

    async def fake_run_agent(message, token, **kwargs):
        captured.update(kwargs)
        return {"answer": "今日积分 25", "steps": [{"tool": "get_today_points", "result": "{}"}]}

    monkeypatch.setattr(expert_module, "run_agent", fake_run_agent)

    result = await expert_module.query_data("我的积分", "背景", "jwt")

    assert result["available"] is True
    assert result["summary"] == "今日积分 25"
    assert "search_knowledge" not in captured["allowed_tools"]
    assert "get_today_points" in captured["allowed_tools"]
    assert captured["system_prompt"].startswith("你是悦动的数据查询专家")


async def test_expert_degrades_when_agent_fails(monkeypatch):
    async def broken_run_agent(*args, **kwargs):
        raise RuntimeError("mcp down")

    monkeypatch.setattr(expert_module, "run_agent", broken_run_agent)

    result = await expert_module.query_data("我的积分", "", "jwt")

    assert result["available"] is False
    assert "暂时无法查询" in result["summary"]
    assert result["toolCalls"] == []
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/services/test_data_expert.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'services.data'`。

- [ ] **Step 3: 创建 Data Expert 文件**

`agent/services/data/__init__.py`：

```python
"""Data Expert：只读业务数据查询服务。"""
```

`agent/services/data/schemas.py`：

```python
"""Data Expert 内部接口请求体。"""

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    """一次数据查询；conversationBrief 是 Coordinator 已裁剪的上下文。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
```

`agent/services/data/expert.py`：

```python
"""Data Expert 的 LLM + MCP 只读工具循环。

在架构中的角色：Coordinator 只把数据类问题交给本模块；本模块复用单 Agent 的
run_agent，但使用数据专家提示词和业务工具白名单，不生成训练计划、不写记忆。
"""

import json
import logging
import time

from app.agent import run_agent

logger = logging.getLogger(__name__)

DATA_SYSTEM_PROMPT = """你是悦动的数据查询专家。只回答用户的积分、排名、运动记录、规则和商品问题。
必须调用工具查询真实数据，不得编造；工具失败或为空时如实说明。
不要给训练计划，不做伤病判断，不输出与数据无关的长篇建议。
"""

DATA_TOOL_WHITELIST = frozenset({
    "get_today_points",
    "get_my_rank",
    "list_sport_records",
    "get_leaderboard",
    "get_sport_rules",
    "search_products",
})


def _history(conversation_brief: str) -> list[dict]:
    """把 Coordinator 传来的文本背景包装成一条 system 消息。"""
    brief = (conversation_brief or "").strip()
    return [{"role": "system", "content": f"会话背景：\n{brief}"}] if brief else []


def _tool_status(result: str) -> str:
    """工具结果里带 error 字段时标记失败，供前端/Coordinator 展示。"""
    try:
        data = json.loads(result or "{}")
    except json.JSONDecodeError:
        return "ok"
    return "error" if isinstance(data, dict) and data.get("error") else "ok"


async def query_data(
        query: str,
        conversation_brief: str,
        token: str,
) -> dict:
    """执行数据查询并返回 DataResult；任何异常都降级为 available=false。"""
    started = time.perf_counter()
    try:
        result = await run_agent(
            query,
            token,
            history=_history(conversation_brief),
            system_prompt=DATA_SYSTEM_PROMPT,
            allowed_tools=DATA_TOOL_WHITELIST,
        )
    except Exception:
        logger.exception("Data Expert 查询失败")
        return {
            "available": False,
            "summary": "暂时无法查询你的运动数据，请稍后再试。",
            "facts": [],
            "toolCalls": [],
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }

    steps = result.get("steps") or []
    tool_calls = [
        {"tool": str(step.get("tool") or ""), "status": _tool_status(step.get("result") or "")}
        for step in steps
        if isinstance(step, dict)
    ]
    answer = str(result.get("answer") or "").strip() or "暂时没有得到有效数据。"
    return {
        "available": True,
        "summary": answer,
        "facts": [],
        "toolCalls": tool_calls,
        "latencyMs": int((time.perf_counter() - started) * 1000),
    }
```

`agent/services/data/api.py`：

```python
"""Data Expert 内部路由：POST /internal/query。"""

from fastapi import APIRouter, Depends, Header, HTTPException

from services.common.auth import require_internal_token

from .expert import query_data
from .schemas import QueryRequest

router = APIRouter(prefix="/internal", tags=["data"])


def _bearer(authorization: str | None) -> str:
    """取出用户 JWT；Data Expert 只把它转给 MCP，不写入 LLM 上下文。"""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少用户登录 token")
    return authorization[7:].strip()


@router.post("/query")
async def query(
        body: QueryRequest,
        authorization: str | None = Header(default=None),
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        _: None = Depends(require_internal_token),
) -> dict:
    """校验内部身份与用户身份后执行只读数据查询。"""
    if not x_user_id:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    return await query_data(body.query, body.conversationBrief or "", _bearer(authorization))
```

`agent/services/data/main.py`：

```python
"""Data Expert 服务入口（8093）。

只提供内部查询与健康检查；不连接 yuedong_agent 数据库，不保存会话。
"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token

from .api import router

app = FastAPI(title="yuedong-data-expert", version="0.1.0")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """进程存活检查；MCP/LLM 的实际可用性在查询失败时按业务结果降级。"""
    return {"status": "UP", "service": "data"}
```

- [ ] **Step 4: 运行测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/services/test_data_expert.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add agent/services/data agent/tests/services/test_data_expert.py
git commit -m "feat: 增加 Data Expert 只读数据服务"
```

---

### Task 5: General Expert 服务（8096）

**Files:**
- Create: `agent/services/general/__init__.py`
- Create: `agent/services/general/schemas.py`
- Create: `agent/services/general/expert.py`
- Create: `agent/services/general/api.py`
- Create: `agent/services/general/main.py`
- Test: `agent/tests/services/test_general_expert.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_general_expert.py`:

```python
"""General Expert 测试：鉴权、JSON 结果、needsData/needsSafety 与失败兜底。"""

import pytest
from fastapi.testclient import TestClient

import services.general.api as api_module
import services.general.expert as expert_module
from app.config import settings
from services.general.main import app


@pytest.fixture
def general_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_answer_requires_internal_token(general_client):
    response = general_client.post(
        "/internal/answer",
        headers={"X-Internal-Token": "wrong"},
        json={"query": "跑步有什么好处"},
    )
    assert response.status_code == 401


def test_answer_returns_expert_result(general_client, monkeypatch):
    async def fake_answer(query, conversation_brief, data_result=None, safety_result=None):
        assert query == "跑步有什么好处"
        assert data_result is None
        return {
            "answer": "跑步可以提升心肺耐力。",
            "sources": [],
            "needsData": False,
            "needsSafety": False,
            "latencyMs": 8,
        }

    monkeypatch.setattr(api_module, "answer_question", fake_answer)

    response = general_client.post(
        "/internal/answer",
        json={"query": "跑步有什么好处", "conversationBrief": "用户: 你好"},
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "跑步可以提升心肺耐力。"


async def test_expert_parses_json_and_data_result(monkeypatch):
    captured: dict = {}

    async def fake_chat_json(system, user, max_tokens=900, timeout=None):
        captured["prompt"] = user
        return {
            "answer": "结合你的数据，今天适合轻松活动。",
            "sources": [],
            "needsData": False,
            "needsSafety": False,
        }

    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.answer_question(
        "今天怎么安排",
        "用户: 最近很累",
        data_result={"summary": "今天积分 25"},
    )

    assert result["answer"].startswith("结合你的数据")
    assert "今天积分 25" in captured["prompt"]
    assert result["needsData"] is False


async def test_expert_falls_back_when_llm_fails(monkeypatch):
    async def broken_chat_json(*args, **kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(expert_module, "chat_json", broken_chat_json)

    result = await expert_module.answer_question("你好", "")

    assert "暂时无法回答" in result["answer"]
    assert result["needsData"] is False
    assert result["needsSafety"] is False
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/services/test_general_expert.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'services.general'`。

- [ ] **Step 3: 创建 General Expert 文件**

`agent/services/general/__init__.py`：

```python
"""General Expert：寒暄、一般健身问答与路由兜底。"""
```

`agent/services/general/schemas.py`：

```python
"""General Expert 内部接口请求体。"""

from typing import Any

from pydantic import BaseModel, Field


class AnswerRequest(BaseModel):
    """一次通用问答；dataResult/safetyResult 由 Coordinator 补调后回填。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
    dataResult: dict[str, Any] | None = None
    safetyResult: dict[str, Any] | None = None
```

`agent/services/general/expert.py`：

```python
"""General Expert 的通用问答实现。

只依赖 LLM 与 Coordinator 传入的背景，不调用 MCP 业务工具、不生成正式训练计划；
发现需要业务数据或安全评估时通过 needsData/needsSafety 交给 Coordinator 补调。
"""

import json
import logging
import time

from app.config import settings
from app.llm import chat_json

logger = logging.getLogger(__name__)

GENERAL_SYSTEM_PROMPT = """你是悦动运动平台的通用健身助手。
回答寒暄、一般健身知识、平台使用说明和兜底问题；不要编造用户积分、排名、记录或商品数据。
如果必须查询业务数据才能回答，返回 needsData=true；如果问题涉及伤病、疼痛、禁忌或高风险动作，
返回 needsSafety=true，并只给保守建议。不要生成正式训练计划。
只输出 JSON：
{"answer":"不超过300字的回答","sources":[],"needsData":false,"needsSafety":false}"""


def _prompt(
        query: str,
        conversation_brief: str,
        data_result: dict | None,
        safety_result: dict | None,
) -> str:
    """拼接通用问答的用户消息，保证补调结果只作为背景出现。"""
    return (
        "会话背景：\n"
        + (conversation_brief or "").strip()[:4000]
        + "\n\n数据结果：\n"
        + json.dumps(data_result, ensure_ascii=False, default=str)
        + "\n\n安全结果：\n"
        + json.dumps(safety_result, ensure_ascii=False, default=str)
        + "\n\n用户问题：\n"
        + query
    )


async def answer_question(
        query: str,
        conversation_brief: str,
        data_result: dict | None = None,
        safety_result: dict | None = None,
) -> dict:
    """返回 GeneralResult；LLM 不可用时给通用兜底话术而不是抛错。"""
    started = time.perf_counter()
    try:
        data = await chat_json(
            GENERAL_SYSTEM_PROMPT,
            _prompt(query, conversation_brief, data_result, safety_result),
            max_tokens=1200,
            timeout=settings.general_timeout,
        )
        answer = str(data.get("answer") or "").strip()
        if not answer:
            raise ValueError("General Expert 没有返回 answer")
        sources = data.get("sources")
        return {
            "answer": answer[:1000],
            "sources": [str(item) for item in sources] if isinstance(sources, list) else [],
            "needsData": bool(data.get("needsData")),
            "needsSafety": bool(data.get("needsSafety")),
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }
    except Exception:
        logger.exception("General Expert 回答失败")
        return {
            "answer": "我暂时无法回答这个问题，请稍后再试。",
            "sources": [],
            "needsData": False,
            "needsSafety": False,
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }
```

`agent/services/general/api.py`：

```python
"""General Expert 内部路由：POST /internal/answer。"""

from fastapi import APIRouter, Depends

from services.common.auth import require_internal_token

from .expert import answer_question
from .schemas import AnswerRequest

router = APIRouter(prefix="/internal", tags=["general"])


@router.post("/answer")
async def answer(
        body: AnswerRequest,
        _: None = Depends(require_internal_token),
) -> dict:
    """通用问答；不需要用户 JWT，避免身份凭证扩散到非数据专家。"""
    return await answer_question(
        body.query,
        body.conversationBrief or "",
        body.dataResult,
        body.safetyResult,
    )
```

`agent/services/general/main.py`：

```python
"""General Expert 服务入口（8096）。

只提供内部问答与健康检查；不连接数据库，不调用 MCP。
"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token

from .api import router

app = FastAPI(title="yuedong-general-expert", version="0.1.0")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    """进程存活检查；LLM 不可用时由 /internal/answer 内部降级。"""
    return {"status": "UP", "service": "general"}
```

- [ ] **Step 4: 运行测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/services/test_general_expert.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add agent/services/general agent/tests/services/test_general_expert.py
git commit -m "feat: 增加 General Expert 通用问答服务"
```

---

### Task 6: 专家 HTTP 客户端与超时配置

**Files:**
- Create: `agent/app/expert_client.py`
- Test: `agent/tests/test_expert_client.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/test_expert_client.py`:

```python
"""专家客户端测试：路径、请求体、JWT 透传与超时。"""

from app import expert_client


async def test_data_client_posts_query_with_user_headers(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"available": True, "summary": "ok"}

        return Response()

    client = expert_client.DataExpertClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.query(
        user_id=7,
        query="我的积分",
        conversation_brief="背景",
        token="jwt",
    )

    assert result["summary"] == "ok"
    assert captured["method"] == "POST"
    assert captured["path"] == "/internal/query"
    assert captured["json"] == {"query": "我的积分", "conversationBrief": "背景"}
    assert captured["headers"]["Authorization"] == "Bearer jwt"
    assert captured["headers"]["X-User-Id"] == "7"
    assert captured["timeout"] == client.timeout


async def test_general_client_posts_answer_without_jwt(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"answer": "ok", "needsData": False}

        return Response()

    client = expert_client.GeneralExpertClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.answer(
        query="跑步有什么好处",
        conversation_brief="背景",
        data_result={"summary": "25"},
    )

    assert result["answer"] == "ok"
    assert captured["path"] == "/internal/answer"
    assert captured["json"] == {
        "query": "跑步有什么好处",
        "conversationBrief": "背景",
        "dataResult": {"summary": "25"},
        "safetyResult": None,
    }
    assert "headers" not in captured or "Authorization" not in captured["headers"]
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_expert_client.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'app.expert_client'`。

- [ ] **Step 3: 新建 `app/expert_client.py`**

```python
"""Coordinator 访问专家服务的内部 HTTP 客户端。

在架构中的角色：把 Data/General 的路径、camelCase 请求体和用户 JWT 透传封装起来，
Coordinator 只关心“调用成功/失败”，失败由编排层决定是否回退单 Agent。
依赖：config.settings、services.common.http.ServiceClient、httpx。
"""

from app.config import settings
from services.common.http import ServiceClient


class DataExpertClient(ServiceClient):
    """Data Expert 客户端；只有它会拿到用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.data_service_url, timeout=settings.data_timeout)

    async def query(
            self,
            *,
            user_id: int,
            query: str,
            conversation_brief: str,
            token: str,
    ) -> dict:
        """调用 POST /internal/query，JWT 与 X-User-Id 只在请求头中传递。"""
        response = await self.request(
            "POST",
            "/internal/query",
            json={"query": query, "conversationBrief": conversation_brief},
            headers={
                "Authorization": f"Bearer {token}",
                "X-User-Id": str(user_id),
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


class GeneralExpertClient(ServiceClient):
    """General Expert 客户端；不携带用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.general_service_url, timeout=settings.general_timeout)

    async def answer(
            self,
            *,
            query: str,
            conversation_brief: str,
            data_result: dict | None = None,
            safety_result: dict | None = None,
    ) -> dict:
        """调用 POST /internal/answer，补调结果通过 body 回填。"""
        response = await self.request(
            "POST",
            "/internal/answer",
            json={
                "query": query,
                "conversationBrief": conversation_brief,
                "dataResult": data_result,
                "safetyResult": safety_result,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


data_client = DataExpertClient()
general_client = GeneralExpertClient()
```

- [ ] **Step 4: 运行测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_expert_client.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add agent/app/expert_client.py agent/tests/test_expert_client.py
git commit -m "feat: 增加 Data/General 专家客户端"
```

---

### Task 7: Coordinator 路由编排与 legacy 回退

**Files:**
- Modify: `agent/app/chat_service.py`
- Modify: `agent/tests/test_chat_service_memory_client.py`
- Modify: `agent/tests/test_coordinator_no_db.py`

- [ ] **Step 1: 先更新/新增失败测试**

在 `agent/tests/test_chat_service_memory_client.py`：

1. 增加导入：

```python
from app.routing import RouteDecision
```

2. 在文件末尾追加以下测试：

```python
class FakeDataClient:
    """记录调用并可预置结果/异常的 Data 专家替身。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = {
            "available": True,
            "summary": "今日运动积分 20，签到积分 5。",
            "facts": [],
            "toolCalls": [{"tool": "get_today_points", "status": "ok"}],
            "latencyMs": 5,
        }
        self.error: Exception | None = None

    async def query(self, **payload):
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result


class FakeGeneralClient:
    """按顺序回放结果或异常的 General 专家替身。"""

    def __init__(self, results: list[dict | Exception]) -> None:
        self.results = list(results)
        self.calls: list[dict] = []

    async def answer(self, **payload):
        self.calls.append(payload)
        item = self.results.pop(0) if self.results else {"answer": "默认回答"}
        if isinstance(item, Exception):
            raise item
        return item


async def _route(route: str) -> RouteDecision:
    return RouteDecision(route, route == "training", route in ("safety", "training"), "测试", "rule")


async def test_data_route_calls_expert_and_saves(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """data 路由：调用 Data Expert、输出 route/agent_status/delta/done 并落库。"""
    fake_data = FakeDataClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("data"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    names = [event["event"] for event in events]
    assert names == ["start", "route", "agent_status", "agent_status", "delta", "done"]
    assert events[1]["data"]["route"] == "data"
    assert events[4]["data"]["content"].startswith("今日运动积分")
    done = events[-1]["data"]
    assert done["route"] == "data"
    assert done["assistant_message_id"] == 2
    assert done["expert_statuses"][0]["agent"] == "data"

    assert fake_data.calls == [
        {
            "user_id": 7,
            "query": "hi",
            "conversation_brief": "",
            "token": "tok",
        },
    ]
    assert fake_client.complete_calls[0]["content"].startswith("今日运动积分")


async def test_data_route_falls_back_to_legacy_on_transport_error(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Data 客户端异常时回退单 Agent，保证用户仍能得到回答。"""
    fake_data = FakeDataClient()
    fake_data.error = httpx.ConnectError("data down")
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("data"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)

    async def fake_stream_agent(message, token, history=None, **kwargs):
        yield {"event": "start", "data": {"model": "m", "tools": 1}}
        yield {"event": "delta", "data": {"content": "兜底回答"}}
        yield {"event": "done", "data": {"answer": "兜底回答", "steps": []}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "兜底回答"
    assert done["route"] == "data"
    assert any(item["agent"] == "legacy" for item in done["expert_statuses"])
    assert fake_client.complete_calls[0]["content"] == "兜底回答"


async def test_general_route_supplements_data_once(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 返回 needsData 时补调 Data 一次，再把结果交回 General。"""
    fake_data = FakeDataClient()
    fake_general = FakeGeneralClient([
        {"answer": "需要先查积分", "needsData": True, "needsSafety": False, "sources": []},
        {"answer": "你的今日积分是 25。", "needsData": False, "needsSafety": False, "sources": []},
    ])
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "你的今日积分是 25。"
    assert len(fake_general.calls) == 2
    assert fake_general.calls[1]["data_result"] == fake_data.result
    assert len(fake_data.calls) == 1


async def test_general_route_stops_after_one_supplement(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """第二次仍 needsData 时不再第三次调用，直接使用第二次回答。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要数据", "needsData": True},
        {"answer": "还是没有数据，但先给你一般建议。", "needsData": True},
    ])
    fake_data = FakeDataClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    assert len(fake_general.calls) == 2
    assert events[-1]["data"]["answer"] == "还是没有数据，但先给你一般建议。"


async def test_general_needs_safety_falls_back_to_legacy(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Phase 1 没有 Safety 服务：needsSafety 时交给单 Agent 保守处理。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要安全评估", "needsData": False, "needsSafety": True},
    ])
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    async def fake_stream_agent(message, token, history=None, **kwargs):
        yield {"event": "start", "data": {}}
        yield {"event": "done", "data": {"answer": "安全兜底回答", "steps": []}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    assert events[-1]["data"]["answer"] == "安全兜底回答"


async def test_safety_and_training_routes_use_legacy_agent(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Phase 1 的 safety/training 都回退单 Agent，不调用 Data/General。"""
    fake_data = FakeDataClient()
    fake_general = FakeGeneralClient([])
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "general_client", fake_general)

    async def fake_stream_agent(message, token, history=None, **kwargs):
        yield {"event": "start", "data": {}}
        yield {"event": "done", "data": {"answer": "legacy training", "steps": []}}

    monkeypatch.setattr(chat_service, "stream_agent", fake_stream_agent)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    assert events[-1]["data"]["answer"] == "legacy training"
    assert fake_data.calls == []
    assert fake_general.calls == []
```

3. 更新既有用例以适配新增的 `start`/`route`/`agent_status` 事件：

- `test_chat_events_completes_and_releases`：在调用前加

```python
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("safety"))
```

并把事件断言改为：

```python
    assert [event["event"] for event in events] == [
        "start", "route", "agent_status", "delta", "delta", "agent_status", "done",
    ]
    assert events[0]["data"]["conversation_id"] == "c1"
    assert events[1]["data"]["route"] == "safety"
```

- `test_chat_events_releases_on_error`：加同样的 `route_query` monkeypatch；事件断言改为：

```python
    assert [event["event"] for event in events] == ["start", "route", "agent_status", "error"]
```

- `test_chat_events_releases_on_cancel`：加同样的 `route_query` monkeypatch，其余断言不变。

- `test_run_chat_maps_lease_lost_event_to_exception`：加同样的 `route_query` monkeypatch。

- 新建 `agent/tests/test_coordinator_no_db.py` 增加新的 Coordinator 源码检查：

```python
def test_phase1_coordinator_files_have_no_db_access():
    """路由/专家客户端/编排层都不得引入数据库访问或 worker。"""
    files = [
        Path("app/main.py"),
        Path("app/chat_service.py"),
        Path("app/routing.py"),
        Path("app/expert_client.py"),
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    for forbidden in (
        "SessionLocal",
        "app.memory.repository",
        "app.memory.context",
        "app.memory.job_repository",
        "MemoryRepository",
        "ConversationRepository",
        "MessageRepository",
        "worker_loop",
    ):
        assert forbidden not in text, forbidden
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_chat_service_memory_client.py tests/test_coordinator_no_db.py -q
```

Expected: FAIL，`AttributeError: module 'app.chat_service' has no attribute 'data_client'`，以及新测试导入失败。

- [ ] **Step 3: 修改 `app/chat_service.py`**

在导入区加入：

```python
from .expert_client import data_client, general_client
from .routing import RouteDecision, route_query
```

把原 `chat_events` 整体替换为以下代码（保留 `prepare_chat`、`run_chat`、`_heartbeat`、`_save_assistant`）：

```python
async def chat_events(prepared: PreparedChat, token: str) -> AsyncIterator[dict[str, Any]]:
    """路由后把请求交给 Data/General/单 Agent，并统一落库与释放租约。

    事件顺序：start -> route -> agent_status -> delta/tool* -> done|error。
    Data/General 失败、safety/training 路由、General 判定需要安全评估时回退 legacy
    单 Agent，保证 Phase 1 在专家服务未覆盖的场景不回归。
    """
    conversation = prepared.conversation
    conversation_id = conversation["id"]
    user_id = conversation["userId"]
    partial = ""
    heartbeat = asyncio.create_task(_heartbeat(prepared))

    try:
        yield {
            "event": "start",
            "data": {
                "model": settings.deepseek_model,
                "conversation_id": conversation_id,
                "title": conversation.get("title"),
                "user_message_id": prepared.user_message["id"],
            },
        }
        decision = await route_query(prepared.user_message["content"])
        yield {"event": "route", "data": decision.event_data()}
        brief = _conversation_brief(prepared.history)

        if decision.route == "data":
            yield _agent_status("data", "running")
            answer, steps, status, _ = await _run_data(prepared, token, brief)
            if answer is None:
                async for event in _legacy_events(prepared, token, decision.route, [status]):
                    if event["event"] == "delta":
                        partial += event["data"].get("content", "")
                    yield event
            else:
                yield _agent_status("data", status["status"], latencyMs=status.get("latencyMs"))
                partial = answer
                yield {"event": "delta", "data": {"content": answer}}
                yield {
                    "event": "done",
                    "data": await _done_payload(prepared, answer, steps, decision.route, [status]),
                }
        elif decision.route == "general":
            yield _agent_status("general", "running")
            answer, steps, statuses = await _run_general(prepared, token, brief)
            if answer is None:
                async for event in _legacy_events(prepared, token, decision.route, statuses):
                    if event["event"] == "delta":
                        partial += event["data"].get("content", "")
                    yield event
            else:
                last_status = statuses[-1]["status"] if statuses else "ok"
                yield _agent_status("general", last_status)
                partial = answer
                yield {"event": "delta", "data": {"content": answer}}
                yield {
                    "event": "done",
                    "data": await _done_payload(prepared, answer, steps, decision.route, statuses),
                }
        else:
            # Phase 1 尚未上线 Safety/Training：直接回退单 Agent
            async for event in _legacy_events(prepared, token, decision.route, []):
                if event["event"] == "delta":
                    partial += event["data"].get("content", "")
                yield event
    except asyncio.CancelledError:
        try:
            await asyncio.shield(_save_assistant(
                prepared,
                partial or "（本次回答被中断）",
                steps=None,
                status="aborted",
            ))
        except LeaseLost:
            logger.warning("租约已丢失，放弃保存中断回答 conversation=%s", conversation_id)
        raise
    except LeaseLost:
        logger.warning("生成租约已失效 conversation=%s", conversation_id)
        yield {
            "event": "error",
            "data": {"message": "该会话已由新的请求接管，请重试", "code": "LEASE_LOST"},
        }
    except Exception as exc:
        logger.exception("多 Agent 编排失败")
        try:
            await asyncio.shield(_save_assistant(
                prepared,
                partial or "（本次回答失败）",
                steps=None,
                status="error",
            ))
        except LeaseLost:
            logger.warning("租约已丢失，放弃保存失败回答 conversation=%s", conversation_id)
        yield {"event": "error", "data": {"message": f"Agent 调用失败：{exc}"}}
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        try:
            await asyncio.shield(memory_client.release(
                userId=user_id,
                conversationId=conversation_id,
                token=prepared.lease_token,
            ))
        except asyncio.CancelledError:
            logger.warning("释放租约时被取消 conversation=%s", conversation_id)
            raise
        except Exception:
            logger.exception("释放生成租约失败 conversation=%s", conversation_id)
```

在 `_heartbeat` 之后、`_save_assistant` 之前加入以下辅助函数：

```python
def _conversation_brief(history: list[dict[str, Any]] | None) -> str:
    """把 L1 上下文压成专家可读的短背景，最多 4000 字。"""
    lines: list[str] = []
    for item in (history or [])[-8:]:
        content = str(item.get("content") or "").strip()
        if content:
            lines.append(f"{item.get('role', 'user')}: {content}")
    return "\n".join(lines)[:4000]


def _agent_status(agent: str, status: str, **extra: Any) -> dict[str, Any]:
    """统一的 agent_status 事件；latencyMs 为空时不写入。"""
    data = {"agent": agent, "status": status}
    data.update({key: value for key, value in extra.items() if value is not None})
    return {"event": "agent_status", "data": data}


async def _run_data(
        prepared: PreparedChat,
        token: str,
        brief: str,
) -> tuple[str | None, list[dict[str, Any]], dict[str, Any], dict[str, Any] | None]:
    """调用 Data Expert；transport/5xx 返回 None 交给 legacy 兜底。"""
    conversation = prepared.conversation
    try:
        result = await data_client.query(
            user_id=conversation["userId"],
            query=prepared.user_message["content"],
            conversation_brief=brief,
            token=token,
        )
    except Exception:
        logger.exception("Data Expert 调用失败")
        return None, [], {"agent": "data", "status": "failed"}, None

    steps = [
        {
            "tool": str(item.get("tool") or ""),
            "status": str(item.get("status") or "ok"),
        }
        for item in (result.get("toolCalls") or [])
        if isinstance(item, dict)
    ]
    summary = str(result.get("summary") or "").strip()
    status = "ok" if result.get("available") else "failed"
    if not result.get("available") or not summary:
        summary = "暂时无法查询到你的运动数据，请稍后再试。"
    return summary, steps, {
        "agent": "data",
        "status": status,
        "latencyMs": result.get("latencyMs"),
    }, result


async def _run_general(
        prepared: PreparedChat,
        token: str,
        brief: str,
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """调用 General Expert；needsData 最多补调一轮，needsSafety 回退 legacy。"""
    statuses: list[dict[str, Any]] = []
    data_steps: list[dict[str, Any]] = []
    try:
        result = await general_client.answer(
            query=prepared.user_message["content"],
            conversation_brief=brief,
        )
    except Exception:
        logger.exception("General Expert 调用失败")
        return None, [], [{"agent": "general", "status": "failed"}]
    statuses.append({
        "agent": "general",
        "status": "ok",
        "latencyMs": result.get("latencyMs"),
    })

    if result.get("needsSafety"):
        return None, [], statuses

    if result.get("needsData"):
        data_answer, data_steps, data_status, raw = await _run_data(prepared, token, brief)
        statuses.append(data_status)
        if data_answer is None:
            return "暂时无法查询到你的运动数据，请稍后再试。", [], statuses
        try:
            result = await general_client.answer(
                query=prepared.user_message["content"],
                conversation_brief=brief,
                data_result=raw,
            )
            statuses.append({
                "agent": "general",
                "status": "ok",
                "latencyMs": result.get("latencyMs"),
            })
        except Exception:
            logger.exception("General Expert 补调后回答失败")
            return data_answer, data_steps, statuses
        if result.get("needsSafety"):
            return None, [], statuses

    answer = str(result.get("answer") or "").strip() or "暂时没有得到有效回答。"
    return answer, data_steps, statuses


async def _done_payload(
        prepared: PreparedChat,
        answer: str,
        steps: list[dict[str, Any]],
        route: str,
        statuses: list[dict[str, Any]],
) -> dict[str, Any]:
    """保存助手消息并组装 done 事件数据。"""
    assistant = await _save_assistant(prepared, answer, steps, "completed")
    return {
        "answer": answer,
        "steps": steps,
        "route": route,
        "expert_statuses": statuses,
        "conversation_id": prepared.conversation["id"],
        "user_message_id": prepared.user_message["id"],
        "assistant_message_id": assistant["id"],
    }


async def _legacy_events(
        prepared: PreparedChat,
        token: str,
        route: str,
        statuses: list[dict[str, Any]],
) -> AsyncIterator[dict[str, Any]]:
    """运行单 Agent 并把 done 事件补成统一结构；start 由外层统一发出。"""
    yield _agent_status("legacy", "running")
    async for event in stream_agent(
            prepared.user_message["content"],
            token,
            history=prepared.history,
    ):
        if prepared.lease_lost:
            raise LeaseLost(prepared.conversation["id"])
        if event["event"] == "start":
            continue
        if event["event"] == "done":
            data = event["data"]
            answer = data.get("answer") or "暂时没有得到有效回答。"
            payload = await _done_payload(
                prepared,
                answer,
                data.get("steps") or [],
                route,
                statuses + [{"agent": "legacy", "status": "ok"}],
            )
            data.update(payload)
            yield _agent_status("legacy", "done")
            yield event
        else:
            yield event
```

- [ ] **Step 4: 运行相关测试确认通过**

Run:
```bash
.venv/Scripts/python.exe -m pytest tests/test_chat_service_memory_client.py tests/test_coordinator_no_db.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 跑全量测试**

Run:
```bash
.venv/Scripts/python.exe -m pytest -q
```

Expected: 全部通过（约 90+ 条）。

- [ ] **Step 6: 提交**

```bash
git add agent/app/chat_service.py agent/tests/test_chat_service_memory_client.py agent/tests/test_coordinator_no_db.py
git commit -m "feat: Coordinator 路由编排与单 Agent 回退"
```

---

### Task 8: 启动脚本、环境变量、README 与 Phase 1 smoke

**Files:**
- Modify: `agent/.env.example`
- Modify: `agent/start-agent.bat`
- Modify: `start-services.bat`
- Modify: `README.md`
- Create: `agent/scripts/phase1_smoke.py`

- [ ] **Step 1: 写 Phase 1 smoke 脚本**

Create `agent/scripts/phase1_smoke.py`:

```python
"""Phase 1 冒烟：只检查服务健康与会话接口，不调用 LLM、不产生费用。

前置：Memory 8092、Data 8093、General 8096、Coordinator 8090 已启动，数据库已迁移。
脚本使用测试用户 999999 新建并删除一个空会话；路由行为由单元测试覆盖。
"""

import sys

import httpx

from app.config import settings

COORDINATOR = "http://127.0.0.1:8090"
HEADERS = {"X-User-Id": "999999"}
INTERNAL_HEADERS = {"X-Internal-Token": settings.internal_token}
TIMEOUT = 10.0

failures: list[str] = []


def _check(name: str, response: httpx.Response) -> None:
    print(f"{name}: {response.status_code}")
    if response.status_code != 200:
        failures.append(f"{name} 期望 200，实际 {response.status_code}: {response.text}")


def _service_health(name: str, url: str) -> None:
    """内部服务健康检查必须带 token。"""
    response = httpx.get(url, headers=INTERNAL_HEADERS, timeout=TIMEOUT)
    _check(name, response)
    if response.status_code == 200 and response.json().get("service") != name:
        failures.append(f"{name} 健康检查 service 字段不匹配：{response.text}")


def main() -> int:
    conversation_id: str | None = None
    try:
        _service_health("memory", "http://127.0.0.1:8092/internal/health")
        _service_health("data", "http://127.0.0.1:8093/internal/health")
        _service_health("general", "http://127.0.0.1:8096/internal/health")

        health = httpx.get(f"{COORDINATOR}/agent/health", timeout=TIMEOUT)
        _check("coordinator health", health)
        if health.status_code == 200:
            body = health.json()
            print("health body", body)
            if body.get("memory") != "UP":
                failures.append(f"memory 非 UP：{body.get('memory')}")

        created = httpx.post(
            f"{COORDINATOR}/agent/conversations",
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        _check("create conversation", created)
        if created.status_code == 200:
            conversation_id = created.json()["id"]
            print("conversation_id", conversation_id)
    finally:
        if conversation_id:
            deleted = httpx.delete(
                f"{COORDINATOR}/agent/conversations/{conversation_id}",
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            _check("cleanup conversation", deleted)

    if failures:
        print("FAIL")
        for item in failures:
            print("-", item)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: 更新 `.env.example`**

在 `MEMORY_SERVICE_URL` 后加入：

```text
# DATA_SERVICE_URL / GENERAL_SERVICE_URL：Coordinator 访问专家服务的地址
DATA_SERVICE_URL=http://127.0.0.1:8093
GENERAL_SERVICE_URL=http://127.0.0.1:8096
# ROUTER_TIMEOUT：LLM 路由超时秒数，默认 5
ROUTER_TIMEOUT=5
# DATA_TIMEOUT / GENERAL_TIMEOUT：专家调用超时秒数，默认 10
DATA_TIMEOUT=10
GENERAL_TIMEOUT=10
```

并把 `SERVICE_NAME` 注释补充 `data`/`general`：

```text
# 每个进程应按实际角色设置：Coordinator=coordinator，Memory=memory，MCP=mcp，
# Data=data，General=general
```

- [ ] **Step 3: 更新 `agent/start-agent.bat`**

把注释和启动顺序改为 Memory → MCP → Data → General → Coordinator，并在 MCP 之后加入：

```bat
REM 3. Data Expert（8093）：业务只读工具，用户 JWT 只在这里使用
start "yuedong-data" cmd /c "set SERVICE_NAME=data&& %CD%\.venv\Scripts\python.exe -m uvicorn services.data.main:app --host 127.0.0.1 --port 8093"
timeout /t 3 /nobreak >nul
REM 4. General Expert（8096）：通用问答，不访问 MCP
start "yuedong-general" cmd /c "set SERVICE_NAME=general&& %CD%\.venv\Scripts\python.exe -m uvicorn services.general.main:app --host 127.0.0.1 --port 8096"
timeout /t 3 /nobreak >nul
REM 5. 最后起 Coordinator（8090），前台运行便于查看日志
```

- [ ] **Step 4: 更新根目录 `start-services.bat`**

在 MCP 启动之后加入：

```bat
REM Data Expert（8093）：只读业务数据
start "yuedong-data" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.data.main:app --host 127.0.0.1 --port 8093"
timeout /t 3 /nobreak >nul
REM General Expert（8096）：通用问答
start "yuedong-general" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.general.main:app --host 127.0.0.1 --port 8096"
timeout /t 3 /nobreak >nul
```

- [ ] **Step 5: 更新 README**

服务表增加：

```markdown
| `yuedong-data` | 8093 | Data Expert：积分、排名、记录、商品等只读查询 |
| `yuedong-general` | 8096 | General Expert：寒暄、一般健身问答与路由兜底 |
```

架构图在 Memory 后增加：

```text
  |-- 内部 HTTP --> yuedong-data    :8093 -> MCP / Java Gateway
  |-- 内部 HTTP --> yuedong-general :8096 -> DeepSeek
```

AI 教练启动段落增加 Data/General 两个终端，并说明：

```markdown
Phase 1 路由：规则命中 `data` 走 Data Expert，`general` 走 General Expert；
`safety`/`training` 暂由单 Agent 兜底，Phase 2 再接 Safety/Training。
```

- [ ] **Step 6: 启动并验证**

Run（三个终端或后台进程）：

```bash
cd C:/Users/86189/Desktop/yuedong/agent
.venv/Scripts/python.exe -m uvicorn services.data.main:app --host 127.0.0.1 --port 8093
.venv/Scripts/python.exe -m uvicorn services.general.main:app --host 127.0.0.1 --port 8096
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
```

然后：

```bash
.venv/Scripts/python.exe scripts/phase1_smoke.py
```

Expected:

```text
memory: 200
data: 200
general: 200
coordinator health: 200
health body {'status': 'UP', ..., 'memory': 'UP'}
create conversation: 200
cleanup conversation: 200
PASS
```

- [ ] **Step 7: 跑全量测试与编译检查**

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m compileall -q app services scripts tests
```

Expected: 测试全部通过；编译无输出。

- [ ] **Step 8: 提交**

```bash
git add agent/.env.example agent/start-agent.bat start-services.bat README.md agent/scripts/phase1_smoke.py
git commit -m "docs: 完成 Phase 1 启动与端到端验证"
```

---

### Task 9: 最终评审、修复与合并

**Files:**
- 可能修改：Task 1–8 涉及的文件

- [ ] **Step 1: 派最终评审**

评审范围：`git diff master...HEAD`。
检查项：
- Coordinator 仍无数据库访问；
- Data 不包含 `search_knowledge`，General 不调用 MCP；
- `safety`/`training` 回退 legacy；
- General needsData 最多补调一轮，needsSafety 回退 legacy；
- SSE 事件顺序、`done` 字段、旧前端兼容；
- 启动脚本/README/smoke 与实际端口一致；
- 测试是否真的覆盖异常路径。

- [ ] **Step 2: 修复阻塞/重要问题**

根据评审结果逐项修复，修复后重新运行：

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe scripts/phase1_smoke.py
```

- [ ] **Step 3: 合并回 master**

```bash
cd C:/Users/86189/Desktop/yuedong
git checkout master
git merge --no-ff feature/multi-agent-phase1 -m "合并 Phase 1：Coordinator 路由与 Data/General 专家"
.venv/Scripts/python.exe -m pytest -q
git branch -d feature/multi-agent-phase1
```

Expected: 合并成功，合并后测试全部通过；不自动推送，等用户确认。

---

## 自检

- **设计覆盖**：路由规则/LLM 兜底（Task 2）、Data Expert（Task 4）、General Expert（Task 5）、SSE route/agent_status（Task 7）、单 Agent fallback（Task 7）、专家失败降级（Task 7）、启动/文档/smoke（Task 8）都有对应任务。
- **Phase 边界**：Safety/Training 不在 Phase 1 实现，明确回退 legacy；没有提前引入 RabbitMQ/outbox。
- **安全边界**：用户 JWT 只进入 Data Expert；General 不带 JWT；Coordinator 仍无数据库访问。
- **无占位符**：每个任务都给出文件、测试、命令和实现代码；没有“按需处理”式步骤。
- **类型一致**：`RouteDecision` 字段 `route/needs_data/needs_safety/reason/source` 在路由、事件和测试中一致；Data 客户端使用 `user_id/query/conversation_brief/token`，General 使用 `query/conversation_brief/data_result/safety_result`。
