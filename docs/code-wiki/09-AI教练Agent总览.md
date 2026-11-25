# 09 · AI 教练 Agent 总览

## 1. 模块定位

`agent/` 是一个 **Python 多进程 AI 教练系统**，对外只暴露 Coordinator（8090，经网关 `/agent/**`）。它把一次对话拆成：

1. **路由**：决定交给哪个专家（数据 / 安全 / 训练 / 通用）；
2. **专家编排**：按依赖并行调用专家，安全专家拥有一票否决权；
3. **持久化**：会话、消息、记忆、摘要、归档全部委托给 Memory Service；
4. **工具调用**：数据类专家通过 MCP Server 以用户 JWT 调用业务网关只读接口；
5. **后置处理**：记忆抽取、摘要、维护、合并、归档由 Memory Service 的 worker 异步完成。

## 2. 进程清单

| 进程 | 入口 | 端口 | 职责 |
|---|---|---|---|
| Coordinator | `python -m app.main`（uvicorn app.main:app） | 8090 | 对外 API、路由、编排、SSE、会话代理 |
| MCP Server | `python -m app.mcp_server` | 8091 | 只读工具（Streamable HTTP `/mcp`） |
| Memory Service | `python -m services.memory.main` | 8092 | 唯一 DB 访问方、会话/记忆/知识库/归档/worker |
| Data Expert | `python -m services.data.main` | 8093 | 业务数据问答（持有用户 JWT） |
| Safety Expert | `python -m services.safety.main` | 8094 | 伤病/风险/禁忌评估 + 否决 |
| Training Expert | `python -m services.training.main` | 8095 | 结构化训练计划 |
| General Expert | `python -m services.general.main` | 8096 | 寒暄/通用问答/兜底 |

## 3. 目录与职责

```text
agent/
├── app/                       # 核心包
│   ├── main.py                # Coordinator HTTP 入口
│   ├── chat_service.py        # 对话生命周期与专家编排
│   ├── routing.py             # 规则 + LLM 路由
│   ├── expert_client.py       # 专家 HTTP 客户端
│   ├── memory_service_client.py
│   ├── safety_guard.py        # 保守兜底、安全文案、冲突检测
│   ├── agent.py               # 单 Agent 流式工具循环
│   ├── llm.py                 # JSON 模式 LLM 调用
│   ├── mcp_server.py          # MCP 工具定义
│   ├── mcp_client.py          # MCP 会话/工具调用
│   ├── tools.py               # 工具实现（网关只读接口）
│   ├── embeddings.py          # fastembed 中文向量
│   ├── rag.py                 # 知识库切块/入库/检索
│   ├── config.py              # pydantic-settings 配置
│   ├── db.py                  # async SQLAlchemy 引擎/会话
│   ├── archive_store.py       # 本地/S3 归档存储
│   └── memory/                # 记忆域（模型、仓储、抽取、摘要、任务、事件）
├── services/
│   ├── common/                # http/auth/observability/metrics/request_context/memory_api
│   ├── memory/                # Memory Service（main + api_* + schemas）
│   ├── data/                  # Data Expert
│   ├── safety/                # Safety Expert
│   ├── training/              # Training Expert
│   └── general/               # General Expert
├── migrations/                # Alembic
├── scripts/                   # 入库/冒烟/回填/redrive
├── eval/                      # 路由器/工具选择/记忆评测
├── tests/                     # pytest
└── knowledge/                 # 知识库 Markdown
```

## 4. 一次请求的完整生命周期

### 4.1 HTTP 入口（`app/main.py`）

所有 `/agent/**` 接口都要求：

- `Authorization: Bearer <JWT>`（`_require_token`）；
- `X-User-Id`（`_require_user`，网关注入）。

`/agent/health` 例外：无需身份，用于存活检查。

对外接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/agent/health` | 存活检查（含 Memory 连通性） |
| POST | `/agent/chat` | 非流式对话 |
| POST | `/agent/chat/stream` | SSE 流式对话 |
| GET/POST | `/agent/conversations` | 会话列表/新建 |
| GET | `/agent/conversations/{id}/messages` | 历史消息分页 |
| PATCH | `/agent/conversations/{id}` | 重命名 |
| DELETE | `/agent/conversations/{id}` | 软删除（归档后清正文） |
| POST/GET | `/agent/conversations/{id}/archive` | 手动归档/查询归档 |
| GET | `/agent/memories` | 列出长期记忆 |
| POST | `/agent/memories/forget-preview` | 自然语言遗忘候选 |
| DELETE | `/agent/memories/{id}` | 删除一条记忆 |

除聊天外，所有接口都是对 Memory Service 的透明代理：上游 4xx/5xx 原样透传，传输异常映射为 503。

### 4.2 prepare

`prepare_chat` 调 Memory `POST /internal/chat/prepare`：

```text
找/建会话（conversation_id 为空则新建，标题取消息前若干字）
client_message_id 幂等检查 -> 409 DUPLICATE_MESSAGE
抢生成租约（token = uuid4，TTL 90s）-> 失败 409 LEASE_BUSY
build_context：长期记忆 + 摘要 + 最近消息，按字符预算裁剪
落库用户消息（带 lease_token）
失败时释放租约，避免会话卡在“生成中”
```

### 4.3 路由（`routing.route_query`）

规则优先（零延迟）：

```text
命中数据关键词（积分/排名/运动记录/商品/优惠券/订单/榜单） -> data
有安全词且无强训练词（疼/痛/伤/风险/禁忌/能不能/可以吗/安全/心脏） -> safety
命中训练关键词（训练计划/计划/训练/怎么练/安排/强度/动作/组数/次数） -> training
其余 -> None，交给 LLM
```

LLM 兜底输出 JSON `{route, needs_data, needs_safety, reason}`：

- route 非法 → 抛错 → 统一回退 `general`；
- `_normalize` 强制修正依赖：training 必须 data+safety，safety 必须 safety-only，data 不依赖。

### 4.4 编排（`chat_service.chat_events`）

| 路由 | 执行顺序 | 失败/降级 |
|---|---|---|
| data | Data Expert → 文本 → done | Data 调用异常 → legacy 单 Agent；`available=false` 时使用「暂时无法查询…」兜底话术 |
| safety | Safety Expert → 确定性文案 | Safety 异常 → 保守拒答（**不回退普通 Agent**） |
| training | 并行 Data + Safety →（Safety 放行）Training → 冲突检查 | Safety 否决 → 直接输出安全建议；Training 失败/冲突 → 安全建议兜底 |
| general | General Expert（可 `needsData/needsSafety` 补调一轮 → 再答） | General 调用异常 → legacy 单 Agent；`available=false` 使用兜底话术 |
| 其他 | legacy 单 Agent | — |

训练链路的关键：即使 Training 返回 `respectsConstraints=true`，Coordinator 还会用 `safety_guard.find_violation` 做一次**确定性冲突检查**，命中禁用动作就判定失败。

### 4.5 租约心跳

- `_heartbeat` 每 `generation_heartbeat_seconds`（默认 30s）调 Memory `POST /internal/lease/renew`；
- 409 表示租约已被接管，置 `lease_lost=True`；
- 生成被取消（前端断开）时，用 `asyncio.shield` 保存半截回答（status=aborted）；
- `finally` 只释放自己持有的 token，重复释放幂等。

### 4.6 complete 与后置任务

`complete` 在 Memory 内完成：

```text
校验会话归属 + lease_token
助手消息幂等键 = clientMessageId + ":assistant"（冲突时改哈希键）
写助手消息（commit=False）
同事务投递：
  RabbitMQ 关闭 -> agent_job（memory_extract，必要时 summary）
  RabbitMQ 开启 -> agent_outbox（conversation.completed，含 shouldSummarize）
commit
```

## 5. SSE 事件协议

```text
event: start
data: {"model":"...","conversation_id":"...","title":"...","user_message_id":...}

event: route
data: {"route":"data|safety|training|general","needs_data":bool,"needs_safety":bool,"reason":"...","source":"rule|llm|fallback"}

event: agent_status
data: {"agent":"data|safety|training|general","status":"running|ok|failed","latencyMs":123}

event: delta
data: {"content":"增量文本"}

event: done
data: {"conversationId","assistantMessage":{...},"steps":[...],"route":...,"agentStatuses":[...]}

event: error
data: {"message":"...","code":"LEASE_LOST"?}
```

前端按事件类型增量渲染；`done` 之后不要继续追加。

## 6. 关键函数索引

| 文件 | 函数/类 | 说明 |
|---|---|---|
| `app/chat_service.py` | `prepare_chat` | 前置准备与异常映射 |
| | `chat_events` | 路由 + 编排 + 落库 + 释放租约 |
| | `run_chat` | 非流式包装 |
| | `_run_data/_run_safety/_run_training/_run_general` | 单专家调用与降级 |
| | `_legacy_events` | 单 Agent 兜底 |
| `app/routing.py` | `rule_route/llm_route/route_query` | 路由 |
| `app/agent.py` | `stream_agent` | LLM + MCP 多轮工具循环（最多 `agent_max_steps` 轮） |
| | `run_agent` | 非流式 |
| `app/llm.py` | `chat_json/parse_json` | JSON 模式与围栏清理 |
| `app/safety_guard.py` | `conservative_safety/safety_answer/find_violation` | 安全兜底 |
| `app/mcp_server.py` | `_run` + 7 个工具 | 工具边界 |
| `app/tools.py` | `execute_tool` | 工具分发与错误包装 |
| `app/memory_service_client.py` | `prepare/complete/release/renew` | Memory 客户端 |
| `app/expert_client.py` | 4 个专家客户端 | 专家调用 |

## 7. 配置（`agent/.env`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 空 | 必填 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容地址 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | 模型名 |
| `GATEWAY_BASE_URL` | `http://127.0.0.1:8080` | 业务网关 |
| `INTERNAL_TOKEN` | 空 | 服务间鉴权，必填 |
| `MEMORY_SERVICE_URL` | `http://127.0.0.1:8092` | Memory |
| `DATA/Safety/Training/General_SERVICE_URL` | 8093-8096 | 专家地址 |
| `MCP_URL` | `http://127.0.0.1:8091/mcp` | MCP |
| `AGENT_MAX_STEPS` | 5 | 工具循环上限 |
| `REQUEST_TIMEOUT` | 30 | LLM 超时 |
| `ROUTER/DATA/GENERAL/SAFETY/TRAINING_TIMEOUT` | 5/10/10/8/20 | 各阶段预算 |
| `CHAT_RECENT_MESSAGES` | 12 | L1 最近消息条数 |
| `CHAT_MAX_CONTEXT_CHARS` | 12000 | L1 字符预算 |
| `GENERATION_LEASE_SECONDS` | 90 | 租约 TTL |
| `GENERATION_HEARTBEAT_SECONDS` | 30 | 心跳间隔 |
| `SUMMARY_EVERY_MESSAGES` | 8 | 摘要触发周期 |
| `MEMORY_TOP_K` | 5 | 记忆召回条数 |
| `MEMORY_MAX_DISTANCE` | 0.65 | 召回距离上限 |
| `MEMORY_MIN_CONFIDENCE` | 0.60 | 召配置信度下限 |
| `MEMORY_CONSOLIDATE_THRESHOLD` | 0.94 | 合并相似度阈值 |
| `RABBITMQ_ENABLED` | false | 开启后走 outbox |
| `MEMORY_WORKER_ENABLED` | true | Memory 内 worker 开关 |
| `KNOWLEDGE_INGEST_ON_STARTUP` | true | 启动预热知识库 |
| `ARCHIVE_BACKEND` | local | local / s3 |
| `POSTGRES_*` | yuedong / yuedong_agent | 数据库连接 |

## 8. 错误码与状态码

| 场景 | HTTP | 说明 |
|---|---|---|
| 缺少 token / X-User-Id | 401 | 未经过网关或未登录 |
| 会话不存在/不属于当前用户 | 404 | Memory 统一返回 |
| `DUPLICATE_MESSAGE` | 409 | 同 clientMessageId 重复提交 |
| `LEASE_BUSY` | 409 | 会话正在生成 |
| `LEASE_LOST` | 409 | 租约被新请求接管 |
| Memory 不可用 | 503 | 传输层异常 |
| LLM/MCP 不可用 | 503 | `AgentError` |
| 内部 token 未配置 | 500 | 部署错误 |
| 内部 token 不匹配 | 401 | — |

## 9. 设计取舍

1. **规则路由优先**：高频意图零模型成本，LLM 只在规则未命中时兜底。
2. **专家窄职责**：每个专家一个提示词、一个输出 JSON schema，便于评测与替换。
3. **安全优先**：Safety 失败保守拒绝；Training 结果必须过确定性检查。
4. **数据库独占**：只有 Memory 连接 PG，Coordinator/MCP/专家都通过 HTTP，边界清晰。
5. **可观测**：统一 `/health`、`/ready`、`/internal/metrics`、`X-Request-Id`。
