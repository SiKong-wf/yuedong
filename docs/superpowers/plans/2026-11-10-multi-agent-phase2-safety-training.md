# Phase 2：Safety + Training 专家链实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 Phase 1 的路由与 Data/General 基础上，加入 Safety Expert（8094）与 Training Expert（8095），实现伤病约束、Safety 一票否决、Data+Safety 并行和 Coordinator 最终安全检查。

**Architecture:** Safety/Training 都是独立 FastAPI 服务，只经 Memory Service 读取记忆与知识库，不持有数据库账号、不接收用户 JWT。Coordinator 在 `safety` 路由只调用 Safety；在 `training` 路由并行调用 Data+Safety，再由 Training 生成计划；Safety 否决优先，Coordinator 对最终计划做确定性冲突检查。

**Tech Stack:** Python 3.11、FastAPI、httpx、OpenAI 兼容接口、pytest/pytest-asyncio、Memory Service 内部 HTTP。

---

## 文件结构与职责

| 文件 | 职责 |
|---|---|
| `agent/app/safety_guard.py` | 安全结果兜底、安全文案、禁用动作冲突检测 |
| `agent/services/common/memory_api.py` | Safety/Training 只读访问 Memory 的记忆与知识库 |
| `agent/services/safety/*` | Safety Expert 8094：allowed/risk/constraints/veto |
| `agent/services/training/*` | Training Expert 8095：结构化训练计划 |
| `agent/app/expert_client.py` | 增加 Safety/Training 内部 HTTP 客户端 |
| `agent/app/chat_service.py` | safety/training 路由、并行调用、否决与最终检查 |
| `agent/tests/test_safety_guard.py` | 兜底文案与冲突检测测试 |
| `agent/tests/services/test_memory_api_client.py` | Memory 只读客户端契约测试 |
| `agent/tests/services/test_safety_expert.py` | Safety API/专家测试 |
| `agent/tests/services/test_training_expert.py` | Training API/专家测试 |
| `agent/tests/test_expert_client.py` | 追加 Safety/Training 客户端测试 |
| `agent/tests/test_chat_service_memory_client.py` | 更新 Phase 1 用例并新增 Phase 2 编排测试 |
| `agent/scripts/phase2_smoke.py` | 健康检查 + 空会话，不调用 LLM |
| 启动脚本、`.env.example`、`README.md` | 启动顺序、端口、Phase 2 说明 |

## 关键契约

- Safety `/internal/review` 请求：`{query, conversationBrief}`，头：`X-Internal-Token`、`X-User-Id`。
- Safety 返回：`{allowed, riskLevel, constraints, blockedReasons, safeAlternatives, sources}`。
- Training `/internal/plan` 请求：`{query, dataResult, safetyResult, conversationBrief}`，头：`X-Internal-Token`、`X-User-Id`。
- Training 返回：`{plan, rationale, sources, respectsConstraints, latencyMs}`。
- Safety 失败：`allowed=false, riskLevel=unknown, blockedReasons=["安全评估服务不可用"]`。
- Training 失败或 Safety 否决：`plan=""`, `respectsConstraints=false`，Coordinator 回退安全文案。
- 路由：
  - `safety` → Safety；
  - `training` → Data ∥ Safety → Training；
  - `general` 的 `needsSafety` → Safety +（可选 Data）→ General；
  - `data` 保持 Phase 1 行为；
  - 未知路由仍回退 legacy。

---

### Task 0: 建立 Phase 2 分支并确认基线

**Files:**
- Modify: 无

- [ ] **Step 1: 建分支**

```bash
cd C:/Users/86189/Desktop/yuedong/agent
git checkout master
git pull --ff-only
git checkout -b feature/multi-agent-phase2
```

Expected: 创建 `feature/multi-agent-phase2`，工作区干净。

- [ ] **Step 2: 基线测试**

```bash
.venv/Scripts/python.exe -m pytest -q
```

Expected: `118 passed`。

---

### Task 1: 安全兜底、安全文案与冲突检测

**Files:**
- Create: `agent/app/safety_guard.py`
- Test: `agent/tests/test_safety_guard.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/test_safety_guard.py`:

```python
"""安全兜底与冲突检测测试：不依赖 LLM。"""

from app.safety_guard import (
    conservative_safety,
    find_violation,
    safety_answer,
)


def test_conservative_safety_shape():
    result = conservative_safety("安全评估服务不可用")

    assert result["allowed"] is False
    assert result["riskLevel"] == "unknown"
    assert result["blockedReasons"] == ["安全评估服务不可用"]
    assert result["constraints"] == []


def test_safety_answer_for_veto_contains_reason_and_advice():
    text = safety_answer({
        "allowed": False,
        "riskLevel": "high",
        "constraints": ["避免跑步"],
        "blockedReasons": ["膝关节急性疼痛"],
        "safeAlternatives": ["游泳"],
    })

    assert "暂不建议" in text
    assert "膝关节急性疼痛" in text
    assert "游泳" in text
    assert "咨询医生" in text


def test_safety_answer_for_allowed_contains_constraints():
    text = safety_answer({
        "allowed": True,
        "riskLevel": "medium",
        "constraints": ["避免跑步", "避免深蹲"],
        "blockedReasons": [],
        "safeAlternatives": ["骑行"],
    })

    assert "可以进行" in text
    assert "避免跑步" in text
    assert "骑行" in text


def test_find_violation_detects_unnegated_action():
    safety = {
        "constraints": ["避免跑步"],
        "blockedReasons": [],
    }

    assert find_violation("周一跑步 5 公里，周三游泳。", safety) == "跑步"


def test_find_violation_ignores_negated_action():
    safety = {
        "constraints": ["避免跑步"],
        "blockedReasons": [],
    }

    assert find_violation("周一游泳，避免跑步和跳跃。", safety) is None
    assert find_violation("不要跑步，改为骑行。", safety) is None


def test_find_violation_returns_none_without_constraints():
    assert find_violation("周一跑步", {}) is None
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/test_safety_guard.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'app.safety_guard'`。

- [ ] **Step 3: 新建 `agent/app/safety_guard.py`**

```python
"""安全结果兜底、可读文案与禁用动作冲突检测。

在架构中的角色：Safety Expert 不可用时给保守结果；Coordinator 和 Training Expert 共用
同一套“计划是否包含被禁止动作”的确定性检查，避免只相信 LLM 的 respectsConstraints。

被谁调用：app/chat_service.py、services/training/expert.py、services/safety/expert.py。
依赖：标准库 re。
"""

import re

RISK_LEVELS = {"low", "medium", "high", "unknown"}

# 同一分句里出现这些词，视为“限制/否定”，不再判定为违反约束
NEGATIONS = ("避免", "不要", "禁止", "不能", "不建议", "暂停", "减少", "替代", "改为", "不可")

# 约束开头常见的动词，去掉后得到具体动作词，例如“避免跑步” -> “跑步”
_ACTION_PREFIX = re.compile(r"^(避免|不要|禁止|不能|不建议|暂停|减少)\s*")


def conservative_safety(reason: str = "安全评估服务不可用") -> dict:
    """Safety 失败时的保守结果：默认不允许，风险未知。"""
    return {
        "allowed": False,
        "riskLevel": "unknown",
        "constraints": [],
        "blockedReasons": [reason],
        "safeAlternatives": [],
        "sources": [],
    }


def _list(value) -> list[str]:
    """把模型返回的列表规整成去空字符串的列表。"""
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def safety_answer(result: dict | None) -> str:
    """把 SafetyResult 转成用户可读的安全建议，不额外调用 LLM。"""
    result = result or conservative_safety()
    allowed = bool(result.get("allowed"))
    risk = str(result.get("riskLevel") or "unknown")
    constraints = _list(result.get("constraints"))
    blocked = _list(result.get("blockedReasons"))
    alternatives = _list(result.get("safeAlternatives"))

    if not allowed:
        lines = ["根据安全评估，暂不建议继续。", f"风险等级：{risk}。"]
        if blocked:
            lines.append("原因：" + "；".join(blocked) + "。")
        if constraints:
            lines.append("限制：" + "；".join(constraints) + "。")
        if alternatives:
            lines.append("可考虑：" + "；".join(alternatives) + "。")
        lines.append("如症状持续或加重，请咨询医生或专业教练。")
        return "\n".join(lines)

    if not constraints:
        return "可以进行，注意控制强度并关注身体反馈。"
    lines = ["可以进行，但请遵守以下限制："]
    lines.extend(f"- {item}" for item in constraints)
    if alternatives:
        lines.append("可替代动作：" + "；".join(alternatives) + "。")
    lines.append("训练中如出现疼痛或不适，请立即停止并咨询专业人士。")
    return "\n".join(lines)


def _forbidden_actions(result: dict) -> list[str]:
    """从 constraints/blockedReasons 提取具体动作词。"""
    actions: list[str] = []
    for item in _list(result.get("constraints")) + _list(result.get("blockedReasons")):
        action = _ACTION_PREFIX.sub("", item).strip()
        if action and action not in actions:
            actions.append(action)
    return actions


def find_violation(text: str, result: dict | None) -> str | None:
    """在最终文本中查找未被否定的禁用动作；命中时返回该动作。

    以句号/分号/换行切分句，同一句里出现“避免/不要”等否定词则跳过，
    这样“避免跑步”不会被误判，“周一跑步”会被拦截。
    """
    if not result:
        return None
    actions = _forbidden_actions(result)
    if not actions:
        return None
    for clause in re.split(r"[。；;\n]", text or ""):
        clause = clause.strip()
        if not clause:
            continue
        if any(negation in clause for negation in NEGATIONS):
            continue
        for action in actions:
            if action in clause:
                return action
    return None
```

- [ ] **Step 4: 跑测试确认通过**

```bash
.venv/Scripts/python.exe -m pytest tests/test_safety_guard.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add app/safety_guard.py tests/test_safety_guard.py
git commit -m "feat: 增加安全兜底与计划冲突检测"
```

---

### Task 2: Safety/Training 访问 Memory 的只读客户端

**Files:**
- Create: `agent/services/common/memory_api.py`
- Test: `agent/tests/services/test_memory_api_client.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_memory_api_client.py`:

```python
"""Memory 只读客户端测试：路径、payload、返回解包，不发真实网络请求。"""

from services.common import memory_api as memory_api_module


class FakeResponse:
    def __init__(self, body: dict) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._body


async def test_search_memories_posts_user_and_query(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)
        return FakeResponse({"memories": [{"key": "constraint.knee", "value": "避免跑步"}]})

    client = memory_api_module.MemoryInternalClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.search_memories(7, "膝盖疼", top_k=3)

    assert result == [{"key": "constraint.knee", "value": "避免跑步"}]
    assert captured["method"] == "POST"
    assert captured["path"] == "/internal/memory/search"
    assert captured["json"] == {"userId": 7, "query": "膝盖疼", "topK": 3}


async def test_search_knowledge_posts_query(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)
        return FakeResponse({"chunks": [{"content": "低冲击训练", "source": "guide#1"}]})

    client = memory_api_module.MemoryInternalClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.search_knowledge("膝盖 训练", top_k=2)

    assert result[0]["source"] == "guide#1"
    assert captured["path"] == "/internal/knowledge/search"
    assert captured["json"] == {"query": "膝盖 训练", "topK": 2}
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_memory_api_client.py -q
```

Expected: FAIL，`ModuleNotFoundError`。

- [ ] **Step 3: 新建 `agent/services/common/memory_api.py`**

```python
"""专家服务访问 Memory Service 的只读客户端。

在架构中的角色：Safety/Training 不持有数据库账号，通过 Memory 的内部 API 读取长期记忆
和知识库；User JWT 不进入这里，只由 Data Expert 使用。

被谁调用：services/safety/expert.py、services/training/expert.py。
依赖：config.settings.memory_service_url、services.common.http.ServiceClient。
"""

from app.config import settings
from services.common.http import ServiceClient


class MemoryInternalClient(ServiceClient):
    """Memory 只读接口封装；非 2xx 由 raise_for_status 抛错。"""

    def __init__(self) -> None:
        super().__init__(settings.memory_service_url)

    async def search_memories(
            self,
            user_id: int,
            query: str,
            top_k: int = 5,
    ) -> list[dict]:
        """按自然语言召回长期记忆，返回 Memory Service 的 memories 列表。"""
        response = await self.request(
            "POST",
            "/internal/memory/search",
            json={"userId": user_id, "query": query, "topK": top_k},
        )
        response.raise_for_status()
        return response.json().get("memories") or []

    async def search_knowledge(
            self,
            query: str,
            top_k: int = 4,
    ) -> list[dict]:
        """检索知识库，返回 chunks 列表。"""
        response = await self.request(
            "POST",
            "/internal/knowledge/search",
            json={"query": query, "topK": top_k},
        )
        response.raise_for_status()
        return response.json().get("chunks") or []


memory_api = MemoryInternalClient()
```

- [ ] **Step 4: 跑测试确认通过**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_memory_api_client.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add services/common/memory_api.py tests/services/test_memory_api_client.py
git commit -m "feat: 增加专家访问 Memory 的只读客户端"
```

---

### Task 3: Safety Expert 服务（8094）

**Files:**
- Create: `agent/services/safety/__init__.py`
- Create: `agent/services/safety/schemas.py`
- Create: `agent/services/safety/expert.py`
- Create: `agent/services/safety/api.py`
- Create: `agent/services/safety/main.py`
- Modify: `agent/app/config.py`
- Test: `agent/tests/services/test_safety_expert.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_safety_expert.py`:

```python
"""Safety Expert 测试：鉴权、记忆约束合并、失败保守降级。"""

import pytest
from fastapi.testclient import TestClient

import services.safety.api as api_module
import services.safety.expert as expert_module
from app.config import settings
from services.safety.main import app


@pytest.fixture
def safety_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_review_requires_internal_token(safety_client):
    response = safety_client.post(
        "/internal/review",
        headers={"X-Internal-Token": "wrong", "X-User-Id": "7"},
        json={"query": "膝盖疼怎么练"},
    )
    assert response.status_code == 401


def test_review_requires_user_id(safety_client):
    response = safety_client.post("/internal/review", json={"query": "膝盖疼怎么练"})
    assert response.status_code == 401


def test_review_returns_expert_result(safety_client, monkeypatch):
    async def fake_review(query, conversation_brief, user_id):
        assert query == "膝盖疼怎么练"
        assert user_id == 7
        return {
            "allowed": True,
            "riskLevel": "medium",
            "constraints": ["避免跑步"],
            "blockedReasons": [],
            "safeAlternatives": ["游泳"],
            "sources": ["memory:constraint.knee"],
        }

    monkeypatch.setattr(api_module, "review_safety", fake_review)

    response = safety_client.post(
        "/internal/review",
        headers={"X-User-Id": "7"},
        json={"query": "膝盖疼怎么练", "conversationBrief": ""},
    )

    assert response.status_code == 200
    assert response.json()["riskLevel"] == "medium"


async def test_expert_merges_memory_constraints_and_sources(monkeypatch):
    async def fake_memories(user_id, query, top_k=5):
        return [{
            "key": "constraint.knee",
            "type": "constraint",
            "value": "膝盖有伤，避免跑步",
        }]

    async def fake_knowledge(query, top_k=4):
        return [{"content": "低冲击训练建议", "source": "training-guide#1"}]

    async def fake_chat_json(system, user, max_tokens=900, timeout=None):
        assert "膝盖有伤" in user
        return {
            "allowed": True,
            "riskLevel": "medium",
            "constraints": ["避免深蹲"],
            "blockedReasons": [],
            "safeAlternatives": ["游泳"],
            "sources": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", fake_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", fake_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.review_safety("膝盖疼怎么练", "", 7)

    assert result["allowed"] is True
    assert "膝盖有伤，避免跑步" in result["constraints"]
    assert "避免深蹲" in result["constraints"]
    assert any(item.startswith("memory:") for item in result["sources"])
    assert any(item.startswith("knowledge:") for item in result["sources"])


async def test_expert_returns_conservative_when_llm_fails(monkeypatch):
    async def empty_memories(user_id, query, top_k=5):
        return []

    async def empty_knowledge(query, top_k=4):
        return []

    async def broken_chat_json(*args, **kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", broken_chat_json)

    result = await expert_module.review_safety("膝盖疼", "", 7)

    assert result["allowed"] is False
    assert result["riskLevel"] == "unknown"
    assert result["blockedReasons"] == ["安全评估服务不可用"]


async def test_expert_survives_memory_failure(monkeypatch):
    async def broken_memories(*args, **kwargs):
        raise RuntimeError("memory down")

    async def broken_knowledge(*args, **kwargs):
        raise RuntimeError("knowledge down")

    async def fake_chat_json(*args, **kwargs):
        return {
            "allowed": True,
            "riskLevel": "low",
            "constraints": [],
            "blockedReasons": [],
            "safeAlternatives": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", broken_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", broken_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.review_safety("今天能训练吗", "", 7)

    assert result["allowed"] is True
    assert result["sources"] == []
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_safety_expert.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'services.safety'`。

- [ ] **Step 3: 增加 Safety/Training 超时配置并创建 Safety Expert 文件**

先修改 `agent/app/config.py`，在已有 `data_timeout`/`general_timeout` 后加入：

```python
    safety_timeout: float = 8.0
    training_timeout: float = 20.0
```

`agent/services/safety/__init__.py`：

```python
"""Safety Expert：伤病、限制与风险判断。"""
```

`agent/services/safety/schemas.py`：

```python
"""Safety Expert 内部接口请求体。"""

from pydantic import BaseModel, Field


class ReviewRequest(BaseModel):
    """一次安全评估；conversationBrief 是 Coordinator 已裁剪的上下文。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
```

`agent/services/safety/expert.py`：

```python
"""Safety Expert 的 LLM + Memory 约束评估。

只输出 allowed/risk/constraints/veto，不生成训练计划；Memory 或 LLM 失败时一律保守拒绝。
"""

import asyncio
import json
import logging

from app.config import settings
from app.llm import chat_json
from app.safety_guard import RISK_LEVELS, conservative_safety
from services.common.memory_api import memory_api

logger = logging.getLogger(__name__)

SAFETY_SYSTEM_PROMPT = """你是悦动运动平台的安全专家。判断用户当前问题是否存在伤病、疼痛、
禁忌或高风险动作，并给出限制。不要生成完整训练计划。
只输出 JSON：
{"allowed":true,"riskLevel":"low|medium|high|unknown","constraints":["避免跑步"],"blockedReasons":[],"safeAlternatives":["游泳"],"sources":[]}"""


def _str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _memory_state(memories: list[dict], chunks: list[dict]) -> tuple[list[str], list[str]]:
    """提取约束值、拼装来源标识。"""
    constraints: list[str] = []
    sources: list[str] = []
    for item in memories or []:
        value = str(item.get("value") or "").strip()
        if value and item.get("type") == "constraint":
            constraints.append(value)
        key = item.get("key")
        if key:
            sources.append(f"memory:{key}")
    for chunk in chunks or []:
        source = chunk.get("source")
        if source:
            sources.append(f"knowledge:{source}")
    # 去重但保持顺序
    return constraints, list(dict.fromkeys(sources))


def _render_context(memories: list[dict], chunks: list[dict]) -> str:
    lines = ["已知用户记忆："]
    for item in memories or []:
        lines.append(f"- [{item.get('type')}] {item.get('value')}")
    lines.append("知识库片段：")
    for chunk in chunks or []:
        lines.append(f"- {chunk.get('content')}")
    return "\n".join(lines)[:5000]


async def review_safety(query: str, conversation_brief: str, user_id: int) -> dict:
    """评估安全问题；Memory/LLM 异常时返回保守结果而不是抛错。"""
    memories_result, chunks_result = await asyncio.gather(
        memory_api.search_memories(user_id, query, top_k=5),
        memory_api.search_knowledge(query, top_k=4),
        return_exceptions=True,
    )
    memories = [] if isinstance(memories_result, Exception) else memories_result
    chunks = [] if isinstance(chunks_result, Exception) else chunks_result
    memory_constraints, sources = _memory_state(memories, chunks)

    prompt = (
        "会话背景：\n"
        + (conversation_brief or "").strip()[:4000]
        + "\n\n"
        + _render_context(memories, chunks)
        + "\n\n用户问题：\n"
        + query
    )
    try:
        data = await chat_json(
            SAFETY_SYSTEM_PROMPT,
            prompt,
            max_tokens=700,
            timeout=settings.safety_timeout,
        )
        allowed = bool(data.get("allowed", False))
        risk = str(data.get("riskLevel") or data.get("risk_level") or "unknown").lower()
        if risk not in RISK_LEVELS:
            risk = "unknown"
        constraints = _str_list(data.get("constraints"))
        for item in memory_constraints:
            if item not in constraints:
                constraints.append(item)
        llm_sources = _str_list(data.get("sources"))
        merged_sources = list(dict.fromkeys(sources + llm_sources))
        return {
            "allowed": allowed,
            "riskLevel": risk,
            "constraints": constraints,
            "blockedReasons": _str_list(data.get("blockedReasons")),
            "safeAlternatives": _str_list(data.get("safeAlternatives")),
            "sources": merged_sources,
        }
    except Exception:
        logger.exception("Safety Expert 评估失败")
        fallback = conservative_safety()
        fallback["constraints"] = memory_constraints
        fallback["sources"] = sources
        return fallback
```

`agent/services/safety/api.py`：

```python
"""Safety Expert 内部路由：POST /internal/review。"""

from fastapi import APIRouter, Depends, Header, HTTPException

from services.common.auth import require_internal_token

from .expert import review_safety
from .schemas import ReviewRequest

router = APIRouter(prefix="/internal", tags=["safety"])


def _user_id(value: str | None) -> int:
    if not value:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    try:
        return int(value)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc


@router.post("/review")
async def review(
        body: ReviewRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        _: None = Depends(require_internal_token),
) -> dict:
    """安全评估；不接收用户 JWT，只使用内部身份与用户 ID 读取记忆。"""
    return await review_safety(body.query, body.conversationBrief or "", _user_id(x_user_id))
```

`agent/services/safety/main.py`：

```python
"""Safety Expert 服务入口（8094）。"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token

from .api import router

app = FastAPI(title="yuedong-safety-expert", version="0.1.0")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    return {"status": "UP", "service": "safety"}
```

- [ ] **Step 4: 跑测试确认通过**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_safety_expert.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add services/safety tests/services/test_safety_expert.py
git commit -m "feat: 增加 Safety Expert 安全评估服务"
```

---

### Task 4: Training Expert 服务（8095）

**Files:**
- Create: `agent/services/training/__init__.py`
- Create: `agent/services/training/schemas.py`
- Create: `agent/services/training/expert.py`
- Create: `agent/services/training/api.py`
- Create: `agent/services/training/main.py`
- Test: `agent/tests/services/test_training_expert.py`

- [ ] **Step 1: 写失败测试**

Create `agent/tests/services/test_training_expert.py`:

```python
"""Training Expert 测试：Safety 否决、计划生成、冲突检查与失败降级。"""

import pytest
from fastapi.testclient import TestClient

import services.training.api as api_module
import services.training.expert as expert_module
from app.config import settings
from services.training.main import app


@pytest.fixture
def training_client(monkeypatch):
    monkeypatch.setattr(settings, "internal_token", "secret")
    with TestClient(app, headers={"X-Internal-Token": "secret"}) as client:
        yield client


def test_plan_requires_internal_token(training_client):
    response = training_client.post(
        "/internal/plan",
        headers={"X-Internal-Token": "wrong", "X-User-Id": "7"},
        json={"query": "给我一周计划"},
    )
    assert response.status_code == 401


def test_plan_returns_expert_result(training_client, monkeypatch):
    async def fake_create_plan(query, conversation_brief, user_id, data_result=None, safety_result=None):
        assert query == "给我一周计划"
        assert user_id == 7
        return {
            "plan": "周一游泳，周三骑行。",
            "rationale": "低冲击",
            "sources": ["memory:constraint.knee"],
            "respectsConstraints": True,
            "latencyMs": 10,
        }

    monkeypatch.setattr(api_module, "create_plan", fake_create_plan)

    response = training_client.post(
        "/internal/plan",
        headers={"X-User-Id": "7"},
        json={"query": "给我一周计划", "conversationBrief": ""},
    )

    assert response.status_code == 200
    assert response.json()["plan"].startswith("周一游泳")


async def test_safety_veto_skips_llm_and_memory(monkeypatch):
    async def fail_chat_json(*args, **kwargs):
        raise AssertionError("Safety 否决时不应调用 LLM")

    monkeypatch.setattr(expert_module, "chat_json", fail_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        safety_result={"allowed": False, "constraints": ["避免跑步"]},
    )

    assert result["plan"] == ""
    assert result["respectsConstraints"] is False
    assert "安全评估未通过" in result["rationale"]


async def test_plan_passes_data_and_safety_to_prompt(monkeypatch):
    captured: dict = {}

    async def fake_memories(user_id, query, top_k=5):
        return [{"key": "goal.weekly", "value": "每周三次"}]

    async def fake_knowledge(query, top_k=4):
        return [{"content": "低冲击训练", "source": "guide#1"}]

    async def fake_chat_json(system, user, max_tokens=900, timeout=None):
        captured["prompt"] = user
        return {
            "plan": "周一游泳，周三骑行。",
            "rationale": "结合膝盖限制",
            "respectsConstraints": True,
            "sources": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", fake_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", fake_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        data_result={"summary": "本周已运动 2 次"},
        safety_result={"allowed": True, "constraints": ["避免跑步"]},
    )

    assert result["plan"].startswith("周一游泳")
    assert "本周已运动 2 次" in captured["prompt"]
    assert "避免跑步" in captured["prompt"]
    assert any(item.startswith("memory:") for item in result["sources"])


async def test_plan_flags_violation(monkeypatch):
    async def empty_memories(*args, **kwargs):
        return []

    async def empty_knowledge(*args, **kwargs):
        return []

    async def fake_chat_json(*args, **kwargs):
        return {
            "plan": "周一跑步 5 公里。",
            "rationale": "提升心肺",
            "respectsConstraints": True,
            "sources": [],
        }

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", fake_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        safety_result={"allowed": True, "constraints": ["避免跑步"]},
    )

    assert result["respectsConstraints"] is False


async def test_plan_falls_back_when_llm_fails(monkeypatch):
    async def empty_memories(*args, **kwargs):
        return []

    async def empty_knowledge(*args, **kwargs):
        return []

    async def broken_chat_json(*args, **kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(expert_module.memory_api, "search_memories", empty_memories)
    monkeypatch.setattr(expert_module.memory_api, "search_knowledge", empty_knowledge)
    monkeypatch.setattr(expert_module, "chat_json", broken_chat_json)

    result = await expert_module.create_plan(
        "给我一周计划",
        "",
        7,
        safety_result={"allowed": True, "constraints": []},
    )

    assert result["plan"] == ""
    assert result["respectsConstraints"] is False
    assert "生成失败" in result["rationale"]
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_training_expert.py -q
```

Expected: FAIL，`ModuleNotFoundError: No module named 'services.training'`。

- [ ] **Step 3: 创建 Training Expert 文件**

`agent/services/training/__init__.py`：

```python
"""Training Expert：结构化训练计划。"""
```

`agent/services/training/schemas.py`：

```python
"""Training Expert 内部接口请求体。"""

from typing import Any

from pydantic import BaseModel, Field


class PlanRequest(BaseModel):
    """一次训练计划请求；Data/Safety 结果由 Coordinator 传入。"""

    query: str = Field(min_length=1, max_length=2000)
    conversationBrief: str | None = None
    dataResult: dict[str, Any] | None = None
    safetyResult: dict[str, Any] | None = None
```

`agent/services/training/expert.py`：

```python
"""Training Expert 的结构化计划生成。

只接收 Data/Safety 结果并生成计划，不承接 general 问答；Safety 否决时直接拒绝，
生成后再做一次本地禁用动作检查，不能只相信 LLM 的 respectsConstraints。
"""

import asyncio
import json
import logging
import time

from app.config import settings
from app.llm import chat_json
from app.safety_guard import find_violation
from services.common.memory_api import memory_api

logger = logging.getLogger(__name__)

TRAINING_SYSTEM_PROMPT = """你是悦动运动平台的训练计划专家。只生成结构化训练计划，
不回答闲聊，不查询业务数据。必须遵守 safetyResult 中的 constraints 与 blockedReasons；
如果 Safety 不允许，不要生成计划。只输出 JSON：
{"plan":"按天列出的低冲击训练计划","rationale":"为什么这样安排","respectsConstraints":true,"sources":[]}"""


def _str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _render_memory(memories: list[dict]) -> str:
    lines = ["用户偏好/目标："]
    for item in memories or []:
        lines.append(f"- [{item.get('type')}] {item.get('value')}")
    return "\n".join(lines)


def _render_knowledge(chunks: list[dict]) -> str:
    return "\n".join(f"- {item.get('content')}" for item in chunks or [])


def _sources(memories: list[dict], chunks: list[dict], extra: list[str]) -> list[str]:
    sources: list[str] = []
    for item in memories or []:
        if item.get("key"):
            sources.append(f"memory:{item['key']}")
    for chunk in chunks or []:
        if chunk.get("source"):
            sources.append(f"knowledge:{chunk['source']}")
    sources.extend(extra)
    return list(dict.fromkeys(sources))


async def create_plan(
        query: str,
        conversation_brief: str,
        user_id: int,
        data_result: dict | None = None,
        safety_result: dict | None = None,
) -> dict:
    """生成训练计划；Safety 否决、LLM 失败或冲突时返回空计划。"""
    started = time.perf_counter()
    safety = safety_result or {}
    if safety.get("allowed") is False:
        return {
            "plan": "",
            "rationale": "安全评估未通过，暂不生成训练计划。",
            "sources": [],
            "respectsConstraints": False,
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }

    memories_result, chunks_result = await asyncio.gather(
        memory_api.search_memories(user_id, query, top_k=5),
        memory_api.search_knowledge(query, top_k=4),
        return_exceptions=True,
    )
    memories = [] if isinstance(memories_result, Exception) else memories_result
    chunks = [] if isinstance(chunks_result, Exception) else chunks_result

    prompt = (
        "会话背景：\n"
        + (conversation_brief or "").strip()[:3000]
        + "\n\n"
        + _render_memory(memories)
        + "\n\n知识库片段：\n"
        + _render_knowledge(chunks)
        + "\n\n数据结果：\n"
        + json.dumps(data_result, ensure_ascii=False, default=str)
        + "\n\n安全结果：\n"
        + json.dumps(safety_result, ensure_ascii=False, default=str)
        + "\n\n用户问题：\n"
        + query
    )
    try:
        data = await chat_json(
            TRAINING_SYSTEM_PROMPT,
            prompt,
            max_tokens=1600,
            timeout=settings.training_timeout,
        )
    except Exception:
        logger.exception("Training Expert 生成失败")
        return {
            "plan": "",
            "rationale": "训练计划生成失败，请稍后再试。",
            "sources": _sources(memories, chunks, []),
            "respectsConstraints": False,
            "latencyMs": int((time.perf_counter() - started) * 1000),
        }

    plan = str(data.get("plan") or "").strip()
    rationale = str(data.get("rationale") or "").strip()
    respects = bool(data.get("respectsConstraints", True)) and bool(plan)
    if plan and find_violation(plan, safety):
        respects = False
    return {
        "plan": plan[:3000],
        "rationale": rationale[:1500],
        "sources": _sources(memories, chunks, _str_list(data.get("sources"))),
        "respectsConstraints": respects,
        "latencyMs": int((time.perf_counter() - started) * 1000),
    }
```

`agent/services/training/api.py`：

```python
"""Training Expert 内部路由：POST /internal/plan。"""

from fastapi import APIRouter, Depends, Header, HTTPException

from services.common.auth import require_internal_token

from .expert import create_plan
from .schemas import PlanRequest

router = APIRouter(prefix="/internal", tags=["training"])


def _user_id(value: str | None) -> int:
    if not value:
        raise HTTPException(status_code=401, detail="缺少用户身份")
    try:
        return int(value)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="用户身份无效") from exc


@router.post("/plan")
async def plan(
        body: PlanRequest,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        _: None = Depends(require_internal_token),
) -> dict:
    """生成结构化训练计划；不接收用户 JWT。"""
    return await create_plan(
        body.query,
        body.conversationBrief or "",
        _user_id(x_user_id),
        body.dataResult,
        body.safetyResult,
    )
```

`agent/services/training/main.py`：

```python
"""Training Expert 服务入口（8095）。"""

from fastapi import Depends, FastAPI

from services.common.auth import require_internal_token

from .api import router

app = FastAPI(title="yuedong-training-expert", version="0.1.0")
app.include_router(router)


@app.get("/internal/health")
async def health(_: None = Depends(require_internal_token)) -> dict:
    return {"status": "UP", "service": "training"}
```

- [ ] **Step 4: 跑测试确认通过**

```bash
.venv/Scripts/python.exe -m pytest tests/services/test_training_expert.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add services/training tests/services/test_training_expert.py
git commit -m "feat: 增加 Training Expert 训练计划服务"
```

---

### Task 5: 超时配置、Safety/Training 客户端

**Files:**
- Modify: `agent/app/expert_client.py`
- Test: `agent/tests/test_expert_client.py`

- [ ] **Step 1: 写失败测试**

在 `agent/tests/test_expert_client.py` 末尾追加：

```python
async def test_safety_client_posts_review_with_user_header(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"allowed": True, "riskLevel": "low"}

        return Response()

    client = expert_client.SafetyExpertClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.review(
        user_id=7,
        query="膝盖疼怎么练",
        conversation_brief="背景",
    )

    assert result["allowed"] is True
    assert captured["path"] == "/internal/review"
    assert captured["json"] == {"query": "膝盖疼怎么练", "conversationBrief": "背景"}
    assert captured["headers"]["X-User-Id"] == "7"
    assert "Authorization" not in captured["headers"]
    assert captured["timeout"] == client.timeout


async def test_training_client_posts_plan_with_results(monkeypatch):
    captured: dict = {}

    async def fake_request(method, path, **kwargs):
        captured.update(method=method, path=path, **kwargs)

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"plan": "周一游泳", "respectsConstraints": True}

        return Response()

    client = expert_client.TrainingExpertClient()
    monkeypatch.setattr(client, "request", fake_request)

    result = await client.plan(
        user_id=7,
        query="给我一周计划",
        conversation_brief="背景",
        data_result={"summary": "本周两次"},
        safety_result={"allowed": True, "constraints": ["避免跑步"]},
    )

    assert result["plan"] == "周一游泳"
    assert captured["path"] == "/internal/plan"
    assert captured["json"] == {
        "query": "给我一周计划",
        "conversationBrief": "背景",
        "dataResult": {"summary": "本周两次"},
        "safetyResult": {"allowed": True, "constraints": ["避免跑步"]},
    }
    assert captured["headers"]["X-User-Id"] == "7"
    assert "Authorization" not in captured["headers"]
    assert captured["timeout"] == client.timeout
```

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/test_expert_client.py -q
```

Expected: FAIL，`AttributeError: module 'app.expert_client' has no attribute 'SafetyExpertClient'`。

- [ ] **Step 3: 修改 `agent/app/expert_client.py`**

在 `GeneralExpertClient` 后、模块单例前加入：

```python
class SafetyExpertClient(ServiceClient):
    """Safety Expert 客户端；只传 X-User-Id，不携带用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.safety_service_url, timeout=settings.safety_timeout)

    async def review(
            self,
            *,
            user_id: int,
            query: str,
            conversation_brief: str,
    ) -> dict:
        """调用 POST /internal/review。"""
        response = await self.request(
            "POST",
            "/internal/review",
            json={"query": query, "conversationBrief": conversation_brief},
            headers={"X-User-Id": str(user_id)},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()


class TrainingExpertClient(ServiceClient):
    """Training Expert 客户端；不携带用户 JWT。"""

    def __init__(self) -> None:
        super().__init__(settings.training_service_url, timeout=settings.training_timeout)

    async def plan(
            self,
            *,
            user_id: int,
            query: str,
            conversation_brief: str,
            data_result: dict | None = None,
            safety_result: dict | None = None,
    ) -> dict:
        """调用 POST /internal/plan，Data/Safety 结果通过 body 回填。"""
        response = await self.request(
            "POST",
            "/internal/plan",
            json={
                "query": query,
                "conversationBrief": conversation_brief,
                "dataResult": data_result,
                "safetyResult": safety_result,
            },
            headers={"X-User-Id": str(user_id)},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()
```

模块单例改为：

```python
data_client = DataExpertClient()
general_client = GeneralExpertClient()
safety_client = SafetyExpertClient()
training_client = TrainingExpertClient()
```

- [ ] **Step 4: 跑测试确认通过**

```bash
.venv/Scripts/python.exe -m pytest tests/test_expert_client.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 提交**

```bash
git add app/expert_client.py tests/test_expert_client.py
git commit -m "feat: 增加 Safety/Training 专家客户端"
```

---

### Task 6: Coordinator Safety/Training 编排

**Files:**
- Modify: `agent/app/chat_service.py`
- Modify: `agent/tests/test_chat_service_memory_client.py`

- [ ] **Step 1: 先更新测试**

在 `agent/tests/test_chat_service_memory_client.py`：

1. 导入 safety_guard：

```python
from app.safety_guard import conservative_safety
```

2. 增加 Fake 客户端（放在 FakeGeneralClient 后）：

```python
class FakeSafetyClient:
    """记录调用并可预置 SafetyResult 的替身。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = {
            "allowed": True,
            "riskLevel": "medium",
            "constraints": ["避免跑步"],
            "blockedReasons": [],
            "safeAlternatives": ["游泳"],
            "sources": [],
        }
        self.error: Exception | None = None

    async def review(self, **payload):
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result


class FakeTrainingClient:
    """记录调用并可预置 TrainingResult 的替身。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.result = {
            "plan": "周一游泳 30 分钟，周三骑行 40 分钟。",
            "rationale": "低冲击，符合膝盖限制。",
            "sources": ["memory:constraint.knee"],
            "respectsConstraints": True,
            "latencyMs": 20,
        }
        self.error: Exception | None = None

    async def plan(self, **payload):
        self.calls.append(payload)
        if self.error is not None:
            raise self.error
        return self.result
```

3. 替换并新增编排测试（放在文件末尾）：

```python
async def test_safety_route_calls_safety_and_returns_answer(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """safety 路由：只调用 Safety，返回安全文案并落库。"""
    fake_safety = FakeSafetyClient()
    fake_data = FakeDataClient()
    fake_training = FakeTrainingClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("safety"))
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "可以进行" in done["answer"]
    assert "避免跑步" in done["answer"]
    assert len(fake_safety.calls) == 1
    assert fake_data.calls == []
    assert fake_training.calls == []


async def test_safety_veto_skips_training(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Safety allowed=false 时一票否决，不再调用 Training。"""
    fake_safety = FakeSafetyClient()
    fake_safety.result = {
        "allowed": False,
        "riskLevel": "high",
        "constraints": ["避免跑步"],
        "blockedReasons": ["膝关节急性疼痛"],
        "safeAlternatives": ["游泳"],
        "sources": [],
    }
    fake_training = FakeTrainingClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "暂不建议" in done["answer"]
    assert "膝关节急性疼痛" in done["answer"]
    assert fake_training.calls == []
    assert any(item["agent"] == "safety" and item["status"] == "ok"
               for item in done["expert_statuses"])


async def test_training_route_calls_data_safety_then_training(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """training 路由：Data + Safety 后调用 Training，并把两边结果传过去。"""
    fake_data = FakeDataClient()
    fake_safety = FakeSafetyClient()
    fake_training = FakeTrainingClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "data_client", fake_data)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "周一游泳" in done["answer"]
    assert len(fake_data.calls) == 1
    assert len(fake_safety.calls) == 1
    assert len(fake_training.calls) == 1
    assert fake_training.calls[0]["data_result"] == fake_data.result
    assert fake_training.calls[0]["safety_result"] == fake_safety.result
    assert any(item["agent"] == "training" for item in done["expert_statuses"])


async def test_training_plan_violation_is_discarded(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Training 声称合规但包含禁用动作时，Coordinator 最终检查必须丢弃计划。"""
    fake_safety = FakeSafetyClient()
    fake_training = FakeTrainingClient()
    fake_training.result = {
        "plan": "周一跑步 5 公里。",
        "rationale": "提升心肺",
        "sources": [],
        "respectsConstraints": True,
        "latencyMs": 20,
    }
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("training"))
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)
    monkeypatch.setattr(chat_service, "training_client", fake_training)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "周一跑步 5 公里" not in done["answer"]
    assert "暂不建议" not in done["answer"]
    assert "避免跑步" in done["answer"]
    assert any(item["agent"] == "training" and item["status"] == "failed"
               for item in done["expert_statuses"])


async def test_safety_transport_error_is_conservative(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """Safety 服务不可用时返回保守拒答，而不是回退普通单 Agent。"""
    fake_safety = FakeSafetyClient()
    fake_safety.error = httpx.ConnectError("safety down")
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("safety"))
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "暂不建议" in done["answer"]
    assert "安全评估服务不可用" in done["answer"]
    assert any(item["agent"] == "safety" and item["status"] == "failed"
               for item in done["expert_statuses"])


async def test_general_needs_safety_calls_safety_then_general(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 判定 needsSafety 时补调 Safety，再带结果回答。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要安全评估", "needsData": False, "needsSafety": True},
        {"answer": "可以做游泳和骑行，避免跑步。", "needsData": False, "needsSafety": False},
    ])
    fake_safety = FakeSafetyClient()
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "general_client", fake_general)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert done["answer"] == "可以做游泳和骑行，避免跑步。"
    assert len(fake_general.calls) == 2
    assert fake_general.calls[1]["safety_result"] == fake_safety.result
    assert len(fake_safety.calls) == 1


async def test_general_needs_safety_veto_returns_safety_answer(
        fake_client: FakeMemoryClient,
        monkeypatch,
) -> None:
    """General 需要安全评估且 Safety 否决时，直接返回安全文案，不再调 General。"""
    fake_general = FakeGeneralClient([
        {"answer": "需要安全评估", "needsData": False, "needsSafety": True},
    ])
    fake_safety = FakeSafetyClient()
    fake_safety.result = {
        "allowed": False,
        "riskLevel": "high",
        "constraints": ["避免跑步"],
        "blockedReasons": ["急性疼痛"],
        "safeAlternatives": ["游泳"],
        "sources": [],
    }
    monkeypatch.setattr(chat_service, "route_query", lambda message: _route("general"))
    monkeypatch.setattr(chat_service, "general_client", fake_general)
    monkeypatch.setattr(chat_service, "safety_client", fake_safety)

    events = [event async for event in chat_service.chat_events(_prepared(), "tok")]

    done = events[-1]["data"]
    assert "暂不建议" in done["answer"]
    assert len(fake_general.calls) == 1
```

4. 删除/替换 Phase 1 中已不符合 Phase 2 行为的测试：

- 删除 `test_general_needs_safety_falls_back_to_legacy`（由上面的
  `test_general_needs_safety_calls_safety_then_general` 和
  `test_general_needs_safety_veto_returns_safety_answer` 取代）。
- 删除 `test_safety_and_training_routes_use_legacy_agent`（由上面的
  `test_safety_route_calls_safety_and_returns_answer` 和
  `test_training_route_calls_data_safety_then_training` 取代）。
- Phase 1 的 4 个“legacy 事件流”用例（`test_chat_events_completes_and_releases`、
  `test_chat_events_releases_on_error`、`test_chat_events_releases_on_cancel`、
  `test_run_chat_maps_lease_lost_event_to_exception`）原来用 `_route("safety")`
  强制走 legacy；Phase 2 的 `safety` 已改为真实专家，必须把这些 monkeypatch 改成
  `_route("legacy")`，并把 `test_chat_events_completes_and_releases` 中对
  `events[1]["data"]["route"] == "safety"` 的断言改成 `"legacy"`。
  `chat_events` 的 `else` 分支仍承接未知/legacy 路由，因此这些用例继续覆盖
  单 Agent 回退、取消落库和租约释放。

- [ ] **Step 2: 运行测试确认失败**

```bash
.venv/Scripts/python.exe -m pytest tests/test_chat_service_memory_client.py -q
```

Expected: FAIL，`AttributeError: module 'app.chat_service' has no attribute 'safety_client'`。

- [ ] **Step 3: 修改 `app/chat_service.py`**

导入区：

```python
from .expert_client import data_client, general_client, safety_client, training_client
from .safety_guard import conservative_safety, find_violation, safety_answer
```

在 `_run_data` 后加入：

```python
async def _run_safety(
        prepared: PreparedChat,
        brief: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """调用 Safety Expert；transport 异常时返回保守拒答。"""
    try:
        result = await safety_client.review(
            user_id=prepared.conversation["userId"],
            query=prepared.user_message["content"],
            conversation_brief=brief,
        )
    except Exception:
        logger.exception("Safety Expert 调用失败")
        return conservative_safety(), {"agent": "safety", "status": "failed"}
    status = "ok" if result.get("riskLevel") != "unknown" else "failed"
    return result, {"agent": "safety", "status": status}


async def _run_training(
        prepared: PreparedChat,
        brief: str,
        data_result: dict | None,
        safety_result: dict,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """调用 Training Expert；transport 异常返回 None，由安全文案降级。"""
    try:
        result = await training_client.plan(
            user_id=prepared.conversation["userId"],
            query=prepared.user_message["content"],
            conversation_brief=brief,
            data_result=data_result,
            safety_result=safety_result,
        )
    except Exception:
        logger.exception("Training Expert 调用失败")
        return None, {"agent": "training", "status": "failed"}
    status = "ok" if result.get("plan") and result.get("respectsConstraints") else "failed"
    return result, {"agent": "training", "status": status}
```

加入 `_training_answer`（放在 `_run_training` 后）：

```python
def _training_answer(result: dict[str, Any], safety_result: dict[str, Any]) -> str:
    """把 TrainingResult 转成最终文本，并附上 Safety 限制。"""
    lines: list[str] = []
    plan = str(result.get("plan") or "").strip()
    rationale = str(result.get("rationale") or "").strip()
    if plan:
        lines.append(plan)
    if rationale:
        lines.append(f"安排依据：{rationale}")
    constraints = [str(item) for item in safety_result.get("constraints") or [] if str(item).strip()]
    if constraints:
        lines.append("需要遵守：" + "；".join(constraints) + "。")
    alternatives = [
        str(item) for item in safety_result.get("safeAlternatives") or [] if str(item).strip()
    ]
    if alternatives:
        lines.append("可替代动作：" + "；".join(alternatives) + "。")
    lines.append("训练中如出现疼痛或不适，请立即停止并咨询专业人士。")
    return "\n".join(lines)
```

修改 `chat_events` 的分支：把 `safety`/`training` 从 legacy 改为真实专家。完整替换 `if decision.route == "data":` 之后的整个分支块：

```python
        if decision.route == "data":
            yield _agent_status("data", "running")
            answer, steps, status, _ = await _run_data(prepared, token, brief)
            if answer is None:
                async for event in _legacy_events(prepared, token, decision.route, [status], saved):
                    if event["event"] == "delta":
                        partial += event["data"].get("content", "")
                    yield event
            else:
                yield _agent_status("data", status["status"], latencyMs=status.get("latencyMs"))
                partial = answer
                yield {"event": "delta", "data": {"content": answer}}
                payload = await _done_payload(prepared, answer, steps, decision.route, [status])
                saved[0] = True
                yield {"event": "done", "data": payload}
        elif decision.route == "safety":
            yield _agent_status("safety", "running")
            safety_result, safety_status = await _run_safety(prepared, brief)
            yield _agent_status("safety", safety_status["status"])
            answer = safety_answer(safety_result)
            partial = answer
            yield {"event": "delta", "data": {"content": answer}}
            payload = await _done_payload(
                prepared, answer, [], decision.route, [safety_status],
            )
            saved[0] = True
            yield {"event": "done", "data": payload}
        elif decision.route == "training":
            yield _agent_status("data", "running")
            yield _agent_status("safety", "running")
            (data_answer, data_steps, data_status, data_raw), (safety_result, safety_status) = (
                await asyncio.gather(
                    _run_data(prepared, token, brief),
                    _run_safety(prepared, brief),
                )
            )
            yield _agent_status(
                "data", data_status["status"], latencyMs=data_status.get("latencyMs"),
            )
            yield _agent_status("safety", safety_status["status"])
            statuses = [data_status, safety_status]
            if not safety_result.get("allowed"):
                answer = safety_answer(safety_result)
            else:
                yield _agent_status("training", "running")
                training_result, training_status = await _run_training(
                    prepared, brief, data_raw, safety_result,
                )
                statuses.append(training_status)
                trained_ok = bool(
                    training_result
                    and training_result.get("plan")
                    and training_result.get("respectsConstraints")
                    and not find_violation(training_result["plan"], safety_result)
                )
                if trained_ok:
                    answer = _training_answer(training_result, safety_result)
                    yield _agent_status("training", "ok")
                else:
                    # Training 自称合规但最终检查失败时，done 里的状态也要改成 failed
                    statuses[-1] = {"agent": "training", "status": "failed"}
                    answer = "训练计划未通过安全检查，先按以下限制调整：\n" + safety_answer(safety_result)
                    yield _agent_status("training", "failed")
            partial = answer
            yield {"event": "delta", "data": {"content": answer}}
            payload = await _done_payload(
                prepared,
                answer,
                data_steps if data_answer is not None else [],
                decision.route,
                statuses,
            )
            saved[0] = True
            yield {"event": "done", "data": payload}
        elif decision.route == "general":
            yield _agent_status("general", "running")
            answer, steps, statuses = await _run_general(prepared, token, brief)
            if answer is None:
                async for event in _legacy_events(prepared, token, decision.route, statuses, saved):
                    if event["event"] == "delta":
                        partial += event["data"].get("content", "")
                    yield event
            else:
                last_status = statuses[-1]["status"] if statuses else "ok"
                yield _agent_status("general", last_status)
                partial = answer
                yield {"event": "delta", "data": {"content": answer}}
                payload = await _done_payload(prepared, answer, steps, decision.route, statuses)
                saved[0] = True
                yield {"event": "done", "data": payload}
        else:
            async for event in _legacy_events(prepared, token, decision.route, [], saved):
                if event["event"] == "delta":
                    partial += event["data"].get("content", "")
                yield event
```

把 `_run_general` 整体替换为：

```python
async def _run_general(
        prepared: PreparedChat,
        token: str,
        brief: str,
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """General 可补调 Data/Safety 一轮；Safety 否决优先，最多再调一次 General。"""
    statuses: list[dict[str, Any]] = []
    data_steps: list[dict[str, Any]] = []
    data_raw: dict[str, Any] | None = None
    safety_result: dict[str, Any] | None = None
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
        "status": "ok" if result.get("available", True) else "failed",
        "latencyMs": result.get("latencyMs"),
    })
    needs_data = bool(result.get("needsData"))
    needs_safety = bool(result.get("needsSafety"))
    if not needs_data and not needs_safety:
        answer = str(result.get("answer") or "").strip() or "暂时没有得到有效回答。"
        return answer, [], statuses

    tasks = []
    if needs_data:
        tasks.append(_run_data(prepared, token, brief))
    if needs_safety:
        tasks.append(_run_safety(prepared, brief))
    gathered = await asyncio.gather(*tasks)
    index = 0
    if needs_data:
        data_answer, data_steps, data_status, data_raw = gathered[index]
        statuses.append(data_status)
        index += 1
    if needs_safety:
        safety_result, safety_status = gathered[index]
        statuses.append(safety_status)

    if safety_result is not None and not safety_result.get("allowed"):
        return safety_answer(safety_result), data_steps, statuses

    try:
        result = await general_client.answer(
            query=prepared.user_message["content"],
            conversation_brief=brief,
            data_result=data_raw,
            safety_result=safety_result,
        )
        statuses.append({
            "agent": "general",
            "status": "ok" if result.get("available", True) else "failed",
            "latencyMs": result.get("latencyMs"),
        })
    except Exception:
        logger.exception("General Expert 补调后回答失败")
        if needs_safety and safety_result is not None:
            return safety_answer(safety_result), data_steps, statuses
        return "暂时无法回答这个问题，请稍后再试。", data_steps, statuses

    answer = str(result.get("answer") or "").strip() or "暂时没有得到有效回答。"
    if safety_result is not None and find_violation(answer, safety_result):
        answer = safety_answer(safety_result)
    return answer, data_steps, statuses
```

- [ ] **Step 4: 运行相关测试确认通过**

```bash
.venv/Scripts/python.exe -m pytest tests/test_chat_service_memory_client.py tests/test_safety_guard.py -q
```

Expected: 全部通过。

- [ ] **Step 5: 跑全量测试**

```bash
.venv/Scripts/python.exe -m pytest -q
```

Expected: 全部通过。

- [ ] **Step 6: 提交**

```bash
git add app/chat_service.py tests/test_chat_service_memory_client.py
git commit -m "feat: Coordinator 接入 Safety/Training 与安全否决"
```

---

### Task 7: 启动脚本、环境变量、README 与 Phase 2 smoke

**Files:**
- Modify: `agent/.env.example`
- Modify: `agent/start-agent.bat`
- Modify: `start-services.bat`
- Modify: `README.md`
- Create: `agent/scripts/phase2_smoke.py`

- [ ] **Step 1: 新建 `agent/scripts/phase2_smoke.py`**

```python
"""Phase 2 冒烟：只检查 6 个服务健康与空会话，不调用 LLM、不产生费用。"""

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
    response = httpx.get(url, headers=INTERNAL_HEADERS, timeout=TIMEOUT)
    _check(name, response)
    if response.status_code == 200 and response.json().get("service") != name:
        failures.append(f"{name} service 字段不匹配：{response.text}")


def main() -> int:
    conversation_id: str | None = None
    try:
        for name, port in (
                ("memory", 8092),
                ("data", 8093),
                ("safety", 8094),
                ("training", 8095),
                ("general", 8096),
        ):
            _service_health(name, f"http://127.0.0.1:{port}/internal/health")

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

在 `GENERAL_SERVICE_URL` 后加入：

```text
# SAFETY_SERVICE_URL / TRAINING_SERVICE_URL：Coordinator 访问安全与训练专家
SAFETY_SERVICE_URL=http://127.0.0.1:8094
TRAINING_SERVICE_URL=http://127.0.0.1:8095
# SAFETY_TIMEOUT / TRAINING_TIMEOUT：专家调用超时秒数，默认 8 / 20
SAFETY_TIMEOUT=8
TRAINING_TIMEOUT=20
```

`SERVICE_NAME` 注释补充 `Safety=safety，Training=training`。

- [ ] **Step 3: 更新 `agent/start-agent.bat`**

启动顺序改为 Memory → MCP → Data → General → Safety → Training → Coordinator；在 General 之后加入：

```bat
REM 5. Safety Expert（8094）：伤病/风险判断，只读记忆与知识库
start "yuedong-safety" cmd /c "set SERVICE_NAME=safety&& %CD%\.venv\Scripts\python.exe -m uvicorn services.safety.main:app --host 127.0.0.1 --port 8094"
timeout /t 3 /nobreak >nul
REM 6. Training Expert（8095）：结构化训练计划
start "yuedong-training" cmd /c "set SERVICE_NAME=training&& %CD%\.venv\Scripts\python.exe -m uvicorn services.training.main:app --host 127.0.0.1 --port 8095"
timeout /t 3 /nobreak >nul
REM 7. 最后起 Coordinator（8090），前台运行便于查看日志
```

- [ ] **Step 4: 更新根目录 `start-services.bat`**

在 General 启动之后加入：

```bat
REM Safety Expert（8094）：安全评估
start "yuedong-safety" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.safety.main:app --host 127.0.0.1 --port 8094"
timeout /t 3 /nobreak >nul
REM Training Expert（8095）：训练计划
start "yuedong-training" cmd /c "cd /d %BASE%\agent && .venv\Scripts\python.exe -m uvicorn services.training.main:app --host 127.0.0.1 --port 8095"
timeout /t 3 /nobreak >nul
```

- [ ] **Step 5: 更新 README**

服务表增加：

```markdown
| `yuedong-safety` | 8094 | Safety Expert：伤病、风险、限制与安全否决 |
| `yuedong-training` | 8095 | Training Expert：结构化训练计划 |
```

架构图增加：

```text
  |-- 内部 HTTP --> yuedong-safety   :8094 -> Memory Service
  |-- 内部 HTTP --> yuedong-training :8095 -> Memory Service / DeepSeek
```

AI 教练启动段落增加 Safety/Training 两个终端，并说明：

```markdown
Phase 2 路由：`training` 先并行调用 Data + Safety，再由 Training 生成计划；
Safety 一票否决；Coordinator 对最终计划做禁用动作检查。
```

- [ ] **Step 6: 启动并验证**

启动 Safety/Training，重启 Coordinator：

```bash
cd C:/Users/86189/Desktop/yuedong/agent
.venv/Scripts/python.exe -m uvicorn services.safety.main:app --host 127.0.0.1 --port 8094
.venv/Scripts/python.exe -m uvicorn services.training.main:app --host 127.0.0.1 --port 8095
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
```

```bash
.venv/Scripts/python.exe scripts/phase2_smoke.py
```

Expected:

```text
memory: 200
data: 200
safety: 200
training: 200
general: 200
coordinator health: 200
create conversation: 200
cleanup conversation: 200
PASS
```

- [ ] **Step 7: 全量测试与编译**

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m compileall -q app services scripts tests
```

- [ ] **Step 8: 提交**

```bash
git add .env.example start-agent.bat ../start-services.bat ../README.md scripts/phase2_smoke.py
git commit -m "docs: 完成 Phase 2 启动与端到端验证"
```

---

### Task 8: 最终评审、修复与合并

**Files:**
- 可能修改 Task 1–7 涉及的文件

- [ ] **Step 1: 派最终评审**

评审范围：`git diff master...HEAD`。重点：
- Safety/Training 是否只经 Memory 访问记忆/知识库，是否无 DB 账号；
- Safety 失败是否保守拒绝；Training 是否在 Safety 否决时跳过；
- Data + Safety 是否并行；
- Coordinator 是否做最终禁用动作检查；
- 用户 JWT 是否仍未进入 Safety/Training；
- SSE done 的 `expert_statuses` 是否完整；
- 启动脚本/smoke/README 是否一致。

- [ ] **Step 2: 修复阻塞问题并复跑**

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe scripts/phase2_smoke.py
```

- [ ] **Step 3: 合并回 master**

```bash
cd C:/Users/86189/Desktop/yuedong
git checkout master
git merge --no-ff feature/multi-agent-phase2 -m "合并 Phase 2：Safety 与 Training 专家链"
.venv/Scripts/python.exe -m pytest -q
git branch -d feature/multi-agent-phase2
```

不自动推送，等用户确认。

---

## 自检

- **设计覆盖**：Safety 服务/接口/保守失败（Task 3）、Training 服务/计划/冲突（Task 4）、Data+Safety 并行与否决（Task 6）、最终安全检查（Task 6）、Memory 只读访问（Task 2）、启动/smoke（Task 7）均有任务。
- **边界**：Safety/Training 无 DB、无 JWT；Data 仍独占 JWT；Coordinator 无 DB。
- **类型一致**：SafetyResult 字段 `allowed/riskLevel/constraints/blockedReasons/safeAlternatives/sources` 在服务、客户端、Coordinator、测试中一致；TrainingResult 字段 `plan/rationale/sources/respectsConstraints/latencyMs` 一致。
- **无占位符**：所有任务都有文件、测试、命令和实现代码。
