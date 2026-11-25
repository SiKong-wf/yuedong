# 11 · 专家服务与 MCP 工具

## 1. 分层

```text
Coordinator (8090)
  ├─ expert_client → Data(8093) / Safety(8094) / Training(8095) / General(8096)
  ├─ memory_service_client → Memory(8092)
  └─ MCP Client → MCP Server(8091) → 网关(8080) → 业务服务
```

原则：

- **专家只做自己域内的事**，输入输出都是 JSON；
- **只有 Data Expert 持有用户 JWT**（透传给 MCP 调业务接口）；
- **Safety/Training 通过 Memory 只读记忆和知识库**，不持有数据库账号；
- **MCP 只读**，不提供任何写操作；
- 每个服务都有统一的 `/health`、`/ready`、`/internal/metrics`。

## 2. MCP Server（8091）

### 2.1 传输与鉴权

- Streamable HTTP，路径 `/mcp`；
- 从请求头 `Authorization: Bearer` 取用户 token；本地 stdio 调试回退 `YUEDONG_TOKEN`；
- token 不进入 LLM 消息，只存在于 MCP 会话上下文。

### 2.2 工具清单

| 工具 | 参数 | 下游接口 | 说明 |
|---|---|---|---|
| `get_today_points` | 无 | `GET /api/points/today` | 今日积分 |
| `get_my_rank` | `season_id?` | `GET /api/boards/total/my-rank` | 我的排名 |
| `list_sport_records` | `days=7`（1~90） | `GET /api/sport/records/page` | 最近记录，固定首页 30 条 |
| `get_leaderboard` | `top_n=10`（1~20） | `GET /api/boards/total` | 总榜前 N |
| `get_sport_rules` | 无 | `/api/sport/rules` + `/api/sport/types` | 规则并补类型中文名 |
| `search_products` | `keyword?`, `category_id?` | `GET /api/products/page` | 商品搜索，首页 10 条 |
| `search_knowledge` | `query`, `top_k=4` | `POST /internal/knowledge/search`（Memory） | 知识库语义检索 |

### 2.3 统一执行与错误

`tools.execute_tool`：

```text
按 name 分发 -> 调网关（带 Bearer）-> 解包 {code,msg,data}
HTTP >= 400 或 code != 200 -> ToolError
任何异常包装成 {"error": "..."} 返回（不抛出），由模型向用户解释
结果 JSON 截断 5000 字符，防止挤占上下文
```

`mcp_server._run` 缺少 token 时直接返回 JSON 错误字符串，而不是抛异常。

### 2.4 MCP 客户端（`app/mcp_client.py`）

- `open_session(stack, token)`：建立 Streamable HTTP 会话，把 JWT 放在请求头；
- `list_openai_tools(session, allowed_tools)`：把 MCP 工具转成 OpenAI function schema，支持白名单；
- `call_tool(session, name, arguments)`：调用并返回文本结果。

## 3. Data Expert（8093）

### 3.1 输入输出

`POST /internal/query`：

```json
// 请求（headers: X-Internal-Token, X-User-Id, Authorization: Bearer）
{"query": "...", "conversationBrief": "..."}

// 响应
{
  "available": true,
  "summary": "回答文本",
  "facts": [],
  "toolCalls": [{"tool": "get_today_points", "status": "ok"}],
  "usage": {...},
  "latencyMs": 123
}
```

### 3.2 实现

- 复用 `app.agent.run_agent`；
- 提示词：只答积分/排名/记录/规则/商品，必须调工具，不编造，不给训练计划；
- 工具白名单：除 `search_knowledge` 外的 6 个业务工具；
- 任何异常 → `available=false` + 固定话术，由 Coordinator 决定是否 legacy 兜底。

### 3.3 降级

| 情况 | 行为 |
|---|---|
| MCP 不可用 | `run_agent` 抛错 → `available=false` |
| 工具返回 error | 记录 `toolCalls.status=error`，模型解释 |
| 空回答 | `summary` 固定为「暂时没有得到有效数据」 |

## 4. Safety Expert（8094）

### 4.1 输入输出

`POST /internal/review`：

```json
// 请求 headers: X-Internal-Token, X-User-Id
{"query": "...", "conversationBrief": "..."}

// 响应
{
  "allowed": false,
  "riskLevel": "low|medium|high|unknown",
  "constraints": ["避免跑步"],
  "blockedReasons": ["膝关节急性疼痛"],
  "safeAlternatives": ["游泳"],
  "sources": ["memory:constraint.knee_injury", "knowledge:injury.md"],
  "usage": {...}
}
```

### 4.2 流程

```text
并行：
  memory_api.search_memories(user_id, query, top_k=5)
  memory_api.search_knowledge(query, top_k=4)
任一失败 -> conservative_safety()（allowed=false, risk=unknown）
  -> 不假装评估过（避免丢失伤病约束）
渲染记忆 + 知识片段到提示词
chat_json 输出 JSON
解析 allowed/riskLevel/constraints/blockedReasons/safeAlternatives/sources
把记忆中的 constraint 合并进 constraints
LLM 失败 -> conservative_safety() + 保留已召回 constraints/sources
```

### 4.3 关键约束

- **不生成训练计划**；
- **不接收用户 JWT**；
- 失败时**保守拒绝**，Coordinator 不会回退到普通单 Agent；
- 结果中的 constraints 同时供 Training 使用。

## 5. Training Expert（8095）

### 5.1 输入输出

`POST /internal/plan`：

```json
// 请求 headers: X-Internal-Token, X-User-Id
{"query":"...","conversationBrief":"...","dataResult":{...},"safetyResult":{...}}

// 响应
{
  "plan": "按天列出的低冲击训练计划",
  "rationale": "安排依据",
  "sources": ["memory:goal.run_5k", "knowledge:training.md"],
  "respectsConstraints": true,
  "usage": {...},
  "latencyMs": 456
}
```

### 5.2 流程

```text
safety.allowed == false -> 直接返回空计划（不读记忆、不调 LLM）
并行读记忆/知识库（失败降级为空）
提示词：会话背景 + 记忆 + 知识 + Data 结果 + Safety 结果 + 用户问题
chat_json 输出 plan/rationale/respectsConstraints/sources
双重校验：
  respects = LLM 声明 && plan 非空
  plan 命中 safety_guard.find_violation -> respects = false
plan 截断 3000 字，rationale 截断 1500 字
```

### 5.3 失败

- LLM 异常 → 空计划 + 固定说明；
- Coordinator 侧再判一次冲突；失败最终输出「训练计划未通过安全检查 + 安全限制」。

## 6. General Expert（8096）

### 6.1 输入输出

`POST /internal/answer`：

```json
// 请求
{"query":"...","conversationBrief":"...","dataResult":null,"safetyResult":null}

// 响应
{
  "available": true,
  "answer": "不超过 1000 字",
  "sources": [],
  "needsData": false,
  "needsSafety": false,
  "usage": {...},
  "latencyMs": 89
}
```

### 6.2 行为

- 只依赖 LLM + 背景，不调用 MCP；
- 需要业务数据 → `needsData=true`；涉及伤病/风险 → `needsSafety=true`；
- Coordinator 收到标记后并行补调 Data/Safety，再调一次 General 生成最终答案；
- LLM 失败 → `available=false` + 固定话术，Coordinator 可回退 legacy。

## 7. 安全兜底（`app/safety_guard.py`）

| 函数 | 作用 |
|---|---|
| `as_bool` | 严格解析 `"false"` 等，避免 `bool("false") == True` |
| `conservative_safety` | `allowed=false, riskLevel=unknown`，用于所有失败场景 |
| `safety_answer` | 把 SafetyResult 转成确定性中文文案（不调 LLM） |
| `find_violation` | 从 constraints 提取禁用动作，在最终文本中检测未被否定的出现 |

`find_violation` 细节：

- 只认 `constraints`，不把 `blockedReasons` 当动作（否则原因描述会误判）；
- 约束按标点拆句，只处理以「避免/不要/禁止/不能/不建议/暂停/减少」开头的片段；
- 「跑步和跳跃」拆成两个动作；
- 最终文本按句号/分号/逗号/换行切分，同一分句出现否定词则跳过。

## 8. 公共基础设施（`services/common`）

| 模块 | 内容 |
|---|---|
| `http.ServiceClient` | 统一 base_url/timeout；自动写 `X-Internal-Token`、`X-Request-Id`；丢弃调用方伪造的保留头；支持注入 `httpx.MockTransport` |
| `auth.require_internal_token` | `secrets.compare_digest` 定长比较；未配置 → 500，不匹配 → 401 |
| `observability.install_observability` | 挂 `/health`、`/ready`、`/internal/metrics`，注册请求上下文与指标中间件 |
| `metrics.Metrics` | 进程内 Counter，标签排序序列化，`snapshot()` 返回副本 |
| `request_context` | `X-Request-Id` 生成/透传 + contextvar |
| `memory_api.MemoryInternalClient` | Safety/Training 只读 Memory（记忆 + 知识库） |

## 9. 失败降级矩阵

| 组件失败 | 影响 | 降级 |
|---|---|---|
| Memory 不可用 | 无法 prepare/complete | Coordinator 返回 503 |
| 租约被接管 | 旧请求写入被拒 | SSE `error` + code=`LEASE_LOST`；非流式 409 |
| Router LLM 失败 | 无法用 LLM 路由 | 回退 `general`（source=fallback） |
| Data Expert 失败 | 数据类问题无答案 | legacy 单 Agent |
| Safety 记忆/LLM 失败 | 无法确认安全 | 保守拒答（不回退） |
| Training LLM 失败/冲突 | 无计划 | 输出安全限制文案 |
| General 失败 | 通用问答无答案 | legacy 单 Agent |
| MCP 不可用 | 所有工具不可用 | Data/legacy 失败并如实说明 |
| 网关 5xx/业务码失败 | 工具报错 | `{"error": ...}` 回灌模型 |
| 知识库检索失败 | 少依据 | Safety/Training 降级为空上下文 |

## 10. 新增一个专家的步骤

1. 新建 `services/<name>/`：`main.py` + `api.py` + `expert.py` + `schemas.py`；
2. `main.py` 调 `install_observability(app, "<name>", ready_check)`，挂载内部路由；
3. 路由统一 `Depends(require_internal_token)`，用户身份用 `X-User-Id`；
4. 在 `config.py` 增加 `*_service_url` 与超时；
5. 在 `expert_client.py` 增加客户端方法；
6. 在 `routing.py` 增加路由规则与 `ROUTES`；
7. 在 `chat_service.chat_events` 增加分支与降级策略；
8. 在 `docker-compose.yaml`/`compose.yaml`、启动脚本、CI 中注册端口；
9. 补 pytest：成功、超时、非法 JSON、空回答四类用例。
