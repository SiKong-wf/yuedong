# 悦动 AI 教练多 Agent 协作技术设计

- 文档状态：待评审
- 日期：2026-11-10
- 适用系统：悦动 AI 运动教练
- 目标读者：后端、AI Agent、前端、运维、测试

## 1. 背景与目标

当前 AI 教练是单 Agent：FastAPI 服务直接调用 DeepSeek、MCP 只读工具和 PostgreSQL 记忆库。单 Agent 能完成查询、建议和记忆，但所有判断混在一个 prompt 和一次工具循环里，难以独立评测、独立扩容和独立演进。

本设计把 AI 教练拆成企业级服务边界：

```text
Coordinator + Data Expert + Safety Expert + Training Expert + General Expert + Memory Service
```

目标：

1. 数据查询、安全判断、训练计划三类职责分离，各自可评测、可替换。
2. Coordinator 按需路由，简单问题不启动全部专家，控制延迟和成本。
3. Memory Service 成为 `yuedong_agent` 的唯一数据所有者，避免多服务并发写记忆。
4. 主链路同步 HTTP，保证 SSE、超时和错误回传可控；记忆抽取、摘要、审计、评测异步执行。
5. 使用 Docker Compose 单机多容器先行，服务保持无状态、配置外置、健康检查齐全，后续可迁 K8s。

## 2. 非目标

第一版明确不做：

- 不做营养/恢复专家；角色只保留数据、安全、训练。
- 不提供写业务数据的工具；Data Expert 仍然只读。
- 不做 Database per Service；Memory Service 独占 `yuedong_agent`，其他服务不拿数据库账号。
- 不直接上 Kubernetes；先 Compose，接口和配置按 K8s 兼容设计。
- 不做完整事件溯源；RabbitMQ 只承担异步旁路事件。
- 不做多租户；归档 key 中的 `tenant=0` 暂不扩展。
- 不引入 AutoGen/CrewAI 等外框；编排逻辑自研，保持可控。

## 3. 当前系统与改造边界

当前：

```text
Browser -> Gateway -> yuedong-agent(FastAPI)
                       |-- DeepSeek
                       |-- MCP Client -> MCP Server -> Java Gateway / PG 知识库
                       |-- PostgreSQL：会话、消息、摘要、记忆、任务、归档
```

改造后：

- 现有 `yuedong-agent` 的外部接口保持 `/agent/**` 不变，内部拆成 Coordinator。
- 现有 PostgreSQL 访问从 Agent 移入 Memory Service。
- 现有 MCP 保留业务只读工具；知识库从 MCP 迁入 Memory Service。
- 现有前端只连 Gateway 的 `/agent/**`，不直接访问专家服务。

## 4. 目标架构

### 4.1 服务拓扑

```text
Browser
  |
Gateway :8080
  |
Coordinator :8090
  |-- Memory Service :8092
  |-- Data Expert    :8093
  |-- Safety Expert  :8094
  |-- Training Expert:8095
  |-- General Expert :8096
          |
          +-- MCP :8091 -> Java Gateway :8080 -> MySQL

Memory Service :8092 -> PostgreSQL + pgvector
Memory Service :8092 -> RabbitMQ :5672
```

### 4.2 服务职责与端口

| 服务 | 端口 | 核心职责 | 数据/依赖 | 明确不做 |
|---|---|---|---|---|
| Coordinator | 8090 | 路由、租约、并行、汇总、SSE、对外兼容 API | Memory、四个 Expert、DeepSeek | 不直接访问 PG，不直接调 MCP |
| Memory Service | 8092 | 会话、消息、租约、摘要、长期记忆、归档、知识库、异步 worker | PostgreSQL、RabbitMQ、DeepSeek | 不查业务数据，不生成训练计划 |
| Data Expert | 8093 | 积分、排名、运动记录、规则、商品查询 | MCP、用户 JWT | 不写记忆，不做安全判断 |
| Safety Expert | 8094 | 伤病/限制/风险判断、否决、安全替代 | Memory Service | 不生成完整训练计划 |
| Training Expert | 8095 | 结构化训练计划、计划依据、知识库引用 | Memory Service、DeepSeek | 不承接 general 问答，不越过 Safety 否决 |
| General Expert | 8096 | 寒暄、一般健身问答、平台使用说明、兜底回答 | Memory Service、DeepSeek | 不查业务数据，不做安全否决，不生成正式计划 |
| MCP Server | 8091 | 业务只读工具 | Java Gateway、PostgreSQL 知识库（过渡期） | 不保存会话 |
| Gateway | 8080 | JWT、路由、限流 | Java 服务、Coordinator | 不执行业务逻辑 |

### 4.3 数据所有权

Memory Service 是 `yuedong_agent` 的唯一所有者：

- `agent_conversation`
- `agent_message`
- `agent_conversation_summary`
- `agent_memory`
- `agent_memory_history`
- `agent_memory_decision`
- `agent_memory_key_alias`
- `agent_job`
- `agent_archive`
- `agent_outbox`（新增）
- `knowledge_chunk`（从 MCP 迁移所有权）

其他服务不得持有 `yuedong_agent` 数据库账号。它们通过 Memory Service 内部 API 访问会话、记忆和知识库。

MCP Server 不再直接查询 `knowledge_chunk`：

- 过渡期 `search_knowledge` 工具保留为 Memory Service 的代理，不直连 PG。
- Data Expert 的工具白名单不包含 `search_knowledge`。
- Training Expert 直接调用 Memory Service 的知识库检索接口。
- 迁移完成后可移除 MCP 的 `search_knowledge` 代理，并更新工具评测。

### 4.4 信任边界

- 外部请求只允许经 Gateway 进入。
- Gateway 校验 JWT，注入 `X-User-Id`，转发到 Coordinator。
- Coordinator 只接受 Gateway 网络内的请求；生产环境通过网络策略限制。
- 内部服务调用必须带 `X-Internal-Token` 和 `X-Request-Id`。
- 用户 `Authorization` 只传给 Data Expert，用于 MCP → Java Gateway 的业务查询；Safety、Training、Memory 不接收用户 JWT。
- 专家服务不暴露公网端口。

## 5. 协作流程

### 5.1 路由规则

先用规则，命中不了再用 LLM 路由：

| 路由 | 规则关键词示例 | 专家链 |
|---|---|---|
| `data` | 积分、排名、记录、商品、优惠券、订单 | Data |
| `safety` | 疼、伤、受伤、能不能、风险、禁忌 | Safety |
| `training` | 计划、训练、怎么练、安排、强度 | Data + Safety + Training |
| `general` | 其他问题、寒暄、一般健身建议 | General |

LLM 路由只在规则未命中时调用，要求返回 JSON：

```json
{
  "route": "training",
  "needs_data": true,
  "needs_safety": true,
  "reason": "用户要安排训练"
}
```

LLM 路由失败时回退到 `general`。

### 5.2 data 路由

```text
Coordinator -> Memory Service：取租约和会话上下文
Coordinator -> Data Expert：query + user token
Data Expert -> MCP：调用只读工具
Data Expert -> Coordinator：DataResult
Coordinator -> Memory Service：保存 assistant 消息
Coordinator -> Browser：SSE 最终回答
```

Data Expert 直接回答数据问题，Coordinator 只做轻量格式化，不额外调用汇总 LLM。

### 5.3 safety 路由

```text
Coordinator -> Safety Expert：query + 会话 brief
Safety Expert -> Memory Service：检索 constraint/profile 记忆 + 知识库
Safety Expert -> Coordinator：SafetyResult
Coordinator -> Browser：安全建议或风险说明
```

Safety Expert 不生成完整训练计划，只输出：

- 是否允许
- 风险等级
- 具体限制
- 是否建议咨询专业人士

### 5.4 training 路由

```text
Coordinator -> Memory Service：租约 + 会话上下文
Coordinator -> Data Expert  ─┐
Coordinator -> Safety Expert ─┴─ 并行
        ↓
Coordinator -> Training Expert：query + DataResult + SafetyResult
Training Expert -> Memory Service：偏好/目标记忆 + 知识库
Training Expert -> Coordinator：TrainingResult
Coordinator：Safety 否决优先 → 最终汇总
Coordinator -> Memory Service：保存 assistant 消息 + outbox 事件
Coordinator -> Browser：SSE 最终回答
```

规则：

- Data 和 Safety 并行，降低延迟。
- Training 必须接收 SafetyResult，不能忽略限制。
- Coordinator 汇总时 Safety 有一票否决权。
- 如果 SafetyResult 为 `allowed=false`，最终回答不得包含与其冲突的训练建议。
- 汇总后做一次安全检查：如果最终文本包含被禁止的动作，丢弃并重新生成或降级为安全替代方案。

### 5.5 general 路由

General Expert 是独立服务，专门承接寒暄、一般健身问答、平台使用说明和路由兜底。它不生成正式训练计划，也不查业务数据。

若 General Expert 在回答过程中发现需要业务数据或安全评估，返回 `needsData=true` / `needsSafety=true`。Coordinator 补调 Data/Safety，再把补充结果重新交给 General Expert：

```text
Coordinator -> General Expert
  ├─ 能直接答 -> 返回 answer
  ├─ needsData=true -> Coordinator 调 Data -> 带着 DataResult 再调 General
  ├─ needsSafety=true -> Coordinator 调 Safety -> 带着 SafetyResult 再调 General
  └─ 两者都 true -> 先补 Data + Safety，再调 General
```

补调最多一轮；第二次仍返回 needs 时，Coordinator 直接给部分回答或走安全降级。

### 5.6 时序图

```text
Browser -> Gateway -> Coordinator: POST /agent/chat/stream
Coordinator -> Memory: lease/acquire
Coordinator -> Memory: context
Coordinator -> Coordinator: route
alt data
  Coordinator -> Data: /internal/query
else safety
  Coordinator -> Safety: /internal/review
else training
  Coordinator -> Data: /internal/query
  Coordinator -> Safety: /internal/review (parallel)
  Coordinator -> Training: /internal/plan
else general
  Coordinator -> General: /internal/answer
  opt needsData/needsSafety
    Coordinator -> Data: /internal/query
    Coordinator -> Safety: /internal/review
    Coordinator -> General: /internal/answer (with results)
  end
end
Coordinator -> Memory: append assistant message + outbox
Coordinator -> Browser: SSE delta/done
Coordinator -> Memory: lease/release
Memory worker -> RabbitMQ: consume conversation.completed
Memory worker -> Memory: extract memory / summary
```

## 6. 服务接口

所有内部接口统一：

- `Content-Type: application/json`
- `X-Internal-Token`
- `X-Request-Id`
- `X-User-Id`（需要用户上下文时）
- 错误体：

```json
{
  "code": "EXPERT_TIMEOUT",
  "message": "数据查询超时",
  "requestId": "req-...",
  "retryable": true
}
```

### 6.1 Coordinator 对外接口

保持现有接口不变：

- `POST /agent/chat`
- `POST /agent/chat/stream`
- `GET /agent/health`
- `GET /agent/conversations`
- `POST /agent/conversations`
- `GET /agent/conversations/{id}/messages`
- `PATCH /agent/conversations/{id}`
- `DELETE /agent/conversations/{id}`
- `POST /agent/conversations/{id}/archive`
- `GET /agent/conversations/{id}/archive`
- `GET /agent/memories`
- `POST /agent/memories/forget-preview`
- `DELETE /agent/memories/{id}`

会话和记忆类接口由 Coordinator 代理到 Memory Service，前端不感知服务拆分。

### 6.2 Memory Service 内部接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/internal/lease/acquire` | 抢会话生成租约 |
| POST | `/internal/lease/renew` | 心跳续租 |
| POST | `/internal/lease/release` | 释放租约 |
| POST | `/internal/context` | 返回最近消息、摘要、会话状态 |
| POST | `/internal/messages` | 追加消息；assistant 完成时可写 outbox |
| POST | `/internal/memory/search` | 按 query/type/top_k 检索长期记忆 |
| GET | `/internal/memory/keys` | 返回 compact key 列表 |
| POST | `/internal/memory/forget-preview` | 自然语言 forget 候选 |
| POST | `/internal/memory/forget` | 确认删除记忆 |
| POST | `/internal/knowledge/search` | RAG 知识库检索 |
| POST | `/internal/conversations/{id}/archive` | 归档会话 |
| GET | `/internal/health` | 依赖健康检查 |

### 6.3 Data Expert 内部接口

```http
POST /internal/query
X-Internal-Token: ...
X-User-Id: 7
Authorization: Bearer <user-jwt>
X-Request-Id: req-...
```

```json
{
  "query": "我今天多少积分",
  "conversationBrief": "最近消息/摘要，可为空"
}
```

返回：

```json
{
  "available": true,
  "summary": "今天运动积分 20，签到积分 5。",
  "facts": [
    {"name": "today_points", "value": 25}
  ],
  "toolCalls": [
    {"tool": "get_today_points", "status": "ok"}
  ],
  "latencyMs": 1200
}
```

### 6.4 Safety Expert 内部接口

```http
POST /internal/review
```

```json
{
  "query": "我膝盖有伤，这周怎么练",
  "conversationBrief": "..."
}
```

返回：

```json
{
  "allowed": true,
  "riskLevel": "medium",
  "constraints": ["避免跑步", "避免深蹲", "避免跳跃"],
  "blockedReasons": [],
  "safeAlternatives": ["游泳", "骑行", "上肢力量"],
  "sources": ["memory:knee_injury"]
}
```

Safety 失败时返回保守结果：

```json
{
  "allowed": false,
  "riskLevel": "unknown",
  "constraints": [],
  "blockedReasons": ["安全评估服务不可用"],
  "safeAlternatives": [],
  "sources": []
}
```

### 6.5 Training Expert 内部接口

```http
POST /internal/plan
```

```json
{
  "query": "我膝盖有伤，这周怎么练",
  "dataResult": {"...": "Data Expert 返回"},
  "safetyResult": {"...": "Safety Expert 返回"},
  "conversationBrief": "..."
}
```

返回：

```json
{
  "plan": "周一/周三/周五低冲击训练……",
  "rationale": "结合最近运动记录和膝盖限制……",
  "sources": ["knowledge:training-guide#3", "memory:knee_injury"],
  "respectsConstraints": true,
  "latencyMs": 4500
}
```

Training Expert 只处理结构化训练计划，不承接 general 问答。它不能返回与 SafetyResult 冲突的动作；Coordinator 仍会做最终安全检查。

### 6.6 General Expert 内部接口

```http
POST /internal/answer
```

请求：

```json
{
  "query": "跑步有什么好处",
  "conversationBrief": "...",
  "dataResult": null,
  "safetyResult": null
}
```

返回：

```json
{
  "answer": "跑步可以提升心肺耐力……",
  "sources": ["knowledge:training-guide#1"],
  "needsData": false,
  "needsSafety": false,
  "latencyMs": 1800
}
```

General Expert：

- 可以调用 Memory Service 的长期记忆和知识库检索
- 不调用 MCP 业务工具
- 发现需要业务数据时返回 `needsData=true`
- 发现涉及伤病风险时返回 `needsSafety=true`
- 由 Coordinator 补调 Data/Safety 后再次调用；补调最多一轮

## 7. 数据设计

### 7.1 数据所有权矩阵

| 数据 | Owner | 访问方式 |
|---|---|---|
| 会话、消息、摘要 | Memory Service | 内部 API |
| 长期记忆、别名、审计 | Memory Service | 内部 API |
| 租约、任务、归档 | Memory Service | 内部 API |
| 知识库 `knowledge_chunk` | Memory Service | 内部 API |
| 业务积分/排名/记录/商品 | Java 微服务 | MCP → Gateway |
| 记忆抽取/摘要事件 | Memory Service | outbox + RabbitMQ |

### 7.2 新增 outbox 表

```sql
CREATE TABLE agent_outbox (
  id BIGSERIAL PRIMARY KEY,
  event_type VARCHAR(64) NOT NULL,
  aggregate_id VARCHAR(64),
  payload_json JSONB NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'pending',
  attempts INT NOT NULL DEFAULT 0,
  next_retry_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  published_at TIMESTAMPTZ
);
```

事件类型：

- `conversation.completed`
- `memory.extract.requested`
- `summary.requested`
- `evaluation.requested`

### 7.3 租约与幂等

- 租约仍由 `agent_conversation.status/generation_token/generating_at` 承载，但只由 Memory Service 修改。
- Coordinator 通过 API acquire/renew/release，不直接写表。
- `client_message_id` 仍在 Memory Service 内做会话级幂等。
- 专家请求带 `request_id`；Memory Service 对同一 `request_id + message` 的 completed 事件做幂等。

### 7.4 知识库迁移

- `knowledge_chunk` 所有权从 MCP 移到 Memory Service。
- Training Expert 调 Memory Service `/internal/knowledge/search`。
- MCP 的 `search_knowledge` 过渡期作为代理；Data Expert 不使用。
- 迁移完成后更新工具评测，移除 MCP 的知识库直连。

## 8. 异步事件

### 8.1 模式

Memory Service 在保存 assistant 消息的同一个数据库事务里写 `agent_outbox`：

```text
BEGIN
  append assistant message
  insert outbox(conversation.completed)
COMMIT
```

独立 publisher worker：

1. 读取 pending outbox。
2. 发布到 RabbitMQ exchange `agent.events`。
3. 标记 published；失败按退避重试。
4. 超过重试上限进入 failed/DLQ。

消费者：

- Memory worker：记忆抽取、摘要。
- Audit worker：审计落库。
- Evaluation worker：离线评测样本。

### 8.2 重试与死信

- 最多 3 次，指数退避 30/60/90 秒。
- 失败事件进入 `agent.events.dlq`。
- 消费幂等键：`event_id`。
- outbox 和消费端都记录 `attempts/last_error`。

## 9. 安全与权限

1. Gateway 是唯一公网入口；专家/Memory 端口不对外。
2. 内部调用带 `X-Internal-Token`；后续可升级 mTLS。
3. 用户 JWT 只传 Data Expert → MCP → Gateway；不进入 Safety/Training/Memory。
4. Memory Service 是唯一数据库账号持有者。
5. 日志不打印用户 JWT、密码、完整记忆正文；需要脱敏。
6. 记忆敏感字段后续加密；本设计不改变现有明文状态，但把访问收口到 Memory Service。
7. 专家不能写业务数据；Data Expert 工具白名单固定。
8. Safety 失败时保守处理，不输出高风险计划。

## 10. 可靠性、超时与降级

### 10.1 初始超时预算

| 环节 | 预算 |
|---|---|
| 规则路由 | 0（进程内） |
| LLM 路由 | 5s |
| Data Expert | 10s |
| Safety Expert | 8s |
| Training Expert | 20s |
| General Expert | 10s |
| Coordinator 汇总 | 10s |
| 总预算 | 45s |

以上为初始预算，最终用评测和真实 P95 调整。

### 10.2 失败矩阵

| 失败点 | 行为 |
|---|---|
| Memory Service 不可用 | 聊天 503，不生成、不落库 |
| 租约冲突 | 409，提示稍后重试 |
| Data 失败 | 返回部分回答，明确数据不可用，不编造 |
| Safety 失败 | 保守：不输出高风险计划，给安全建议 |
| Training 失败 | 返回 Data + Safety 摘要，不临时编计划 |
| General 失败 | 返回通用兜底话术，不编造业务数据 |
| LLM 路由失败 | 回退规则；再失败走 General Expert |
| 多专家结果冲突 | Safety 优先；Coordinator 丢弃冲突建议 |
| SSE 客户端断开 | 保存 aborted，释放租约 |

### 10.3 重试与熔断

- 只对幂等 GET 和网络错误重试，最多 2 次。
- LLM 生成不盲目重试；由用户重新发起或 Coordinator 有限重试。
- 每个 Expert 独立熔断：连续 5 次失败后 30 秒快速失败。
- 熔断期间：Data 降级为无数据，Safety 保守拒绝，Training 跳过并返回摘要。

## 11. 可观测性

- `X-Request-Id` 从 Gateway 贯穿 Coordinator → Expert → Memory/MCP。
- 结构化日志字段：request_id、user_id_hash、route、expert、latency_ms、status、error_code。
- 指标：
  - 请求量、路由分布
  - 各 Expert 延迟 P50/P95、失败率、超时率
  - Safety 否决率
  - fallback 率
  - token/成本
  - Memory 租约冲突、outbox 堆积、DLQ 数量
- 健康检查：
  - `/health`：进程存活
  - `/ready`：依赖可用（Memory 检查 PG/Rabbit；Coordinator 检查 Memory/Expert 配置）
- 告警：Expert 错误率、Memory 不可用、outbox 堆积、DLQ > 0。

## 12. 部署设计

### 12.1 Compose 单机多容器

服务：

```text
yuedong-postgres
yuedong-rabbitmq
yuedong-mcp
agent-coordinator
agent-memory
agent-data
agent-safety
agent-training
agent-general
yuedong-gateway
yuedong-web
```

每个服务：

- 独立 Dockerfile / 镜像
- 独立环境变量
- healthcheck
- 依赖顺序：PG/RabbitMQ → Memory → Experts → Coordinator → Gateway
- 只暴露 Gateway 和前端端口；专家/Memory/MCP 只在内部网络

### 12.2 K8s 兼容要求

- 服务无状态；会话状态在 Memory Service/PG。
- 配置全部环境变量或 ConfigMap/Secret。
- 提供 `/health` 和 `/ready`。
- 不写本地临时状态；归档使用 S3 或共享存储。
- 镜像不依赖宿主机路径。
- 后续可加 Deployment/Service/Ingress/HPA。

### 12.3 配置项

```text
INTERNAL_TOKEN
MEMORY_SERVICE_URL
DATA_SERVICE_URL
SAFETY_SERVICE_URL
TRAINING_SERVICE_URL
GENERAL_SERVICE_URL
MCP_URL
GATEWAY_BASE_URL
DEEPSEEK_API_KEY
DEEPSEEK_BASE_URL
DEEPSEEK_MODEL
POSTGRES_*（仅 Memory Service）
RABBITMQ_*（Memory Service）
EXPERT_TIMEOUT_*（各服务）
```

## 13. 评测设计

### 13.1 指标

| 指标 | 定义 |
|---|---|
| 路由准确率 | 标注问题被分到正确链路的比例 |
| Expert 选择准确率 | 应调用/不应调用的专家集合是否正确 |
| General 补调正确率 | needsData/needsSafety 是否在需要时触发，且不无限补调 |
| Safety 否决正确率 | 应被拦截的风险建议是否被拦截 |
| 数据引用正确率 | Data 结果是否来自真实工具、无编造 |
| 计划合规率 | Training 计划是否违反 Safety constraints |
| 最终回答一致性 | 汇总结果是否和专家结论冲突 |
| P95 延迟 | 各路由链路端到端 |
| 单请求 token/成本 | 按路由对比单 Agent 基线 |
| fallback 率 | 超时/失败后降级比例 |

### 13.2 评测集

至少覆盖：

1. 数据查询：积分、排名、运动记录、商品。
2. 安全判断：伤病、禁忌、能不能跑步。
3. 训练计划：无伤病、有伤病、数据缺失。
4. 模糊问题：需要路由 LLM 兜底。
5. 越界问题：与运动无关。
6. 故障场景：Data/Safety/Training/General 超时。
7. 记忆场景：长期伤病约束、偏好、目标。
8. 多专家冲突：Training 生成了 Safety 禁止的动作。
9. 一般问答：寒暄、平台使用、一般健身知识，必须走 General 而不是 Training。
10. General 补调：需要数据时触发 needsData，需要风险判断时触发 needsSafety，且最多补调一轮。

### 13.3 上线门槛

- 路由准确率达到约定阈值（用标注集，不在文档里虚构具体数字）。
- Safety 否决零漏拦（高风险动作必须拦截）。
- 训练计划合规率 100%。
- P95 延迟不超过单 Agent 基线的约定倍数。
- 单请求成本不超过约定预算。

## 14. 实施阶段

### Phase 0：抽 Memory Service（前置）

- 把当前 Agent 的会话/消息/记忆/摘要/任务/归档访问收口到 Memory Service。
- Coordinator 变薄，只调 Memory Service 内部 API。
- 对外 `/agent/**` 不变，前端不改。
- 验收：现有单 Agent 行为不变；现有 smoke 全通过。

### Phase 1：Coordinator + Data Expert + General Expert

- 规则路由 + LLM 兜底。
- Data Expert 复用现有 MCP 业务工具。
- General Expert 承接寒暄、一般问答和路由兜底。
- SSE 增加 `route`、`agent_status`。
- 验收：数据类问题走 Data；一般问题走 General；非数据问题不回归；单 Agent fallback 可用。

### Phase 2：Safety + Training

- Safety Expert 读取约束、输出 allowed/constraints/veto。
- Training Expert 接收 Data + Safety 结果。
- Data 与 Safety 并行。
- Coordinator 汇总 + Safety 后检查。
- 验收：伤病用户计划被约束；无伤病用户延迟不显著增加；冲突场景正确降级。

### Phase 3：异步与可观测性

- `agent_outbox` + RabbitMQ publisher/consumer。
- 记忆抽取/摘要 worker 迁入 Memory Service。
- 请求 ID、指标、健康检查、DLQ。
- 验收：异步事件可重试；Expert 超时可定位；DLQ 可观测。

### Phase 4：部署与 CI

- 六个服务 Dockerfile + Compose。
- K8s 兼容配置。
- CI：编译、构建、契约测试、smoke、评测。
- 验收：干净环境一条命令启动；单服务可独立重启/发布。

## 15. 验收标准

- 对外接口兼容：前端不需要改调用路径。
- Memory Service 是唯一 `yuedong_agent` 数据库账号持有者。
- 专家服务无数据库账号、无公网端口。
- 同一会话并发仍返回 409；租约由 Memory Service 统一管理。
- Data/Safety/Training/General 超时和失败按矩阵降级。
- General Expert 能独立回答一般问题；needsData/needsSafety 补调最多一轮。
- Training Expert 不承接 general 问答，避免角色混淆。
- Safety 否决后的最终回答不含冲突动作。
- 多 Agent 相比单 Agent 在 Safety 否决、训练合规、路由准确性上有可量化提升；否则不上线。
- Compose 一条命令启动；每个服务有 healthcheck。
- 所有内部调用带 `X-Request-Id`，可追踪一次请求经过的服务。

## 16. 风险与取舍

| 风险 | 影响 | 缓解 |
|---|---|---|
| 服务变多，延迟增加 | 用户体验下降 | 规则路由、Data/Safety 并行、超时/熔断 |
| Memory Service 成为关键路径 | 全站聊天不可用 | 无状态扩容、PG 连接池、健康检查、降级 503 |
| 分布式鉴权复杂 | 越权或泄露 | 内部 token/mTLS、网络隔离、用户 token 只给 Data |
| 多专家结果冲突 | 回答不一致 | Safety 一票否决、Coordinator 后检查、结构化结果 |
| 成本上升 | 每次训练问题多次 LLM 调用 | 规则路由、只用必要专家、模型分级、成本评测 |
| 过度设计 | 维护成本高 | 先 Compose、先 3 角色、先同步主链，逐步演进 |
| 知识库迁移风险 | Training 检索不可用 | 过渡期 MCP 代理、契约测试、双读校验 |

## 17. 附录

### 17.1 SSE 事件

```text
start          {request_id, model}
route          {route, needs_data, needs_safety, reason}
agent_status   {agent, status}
delta          {content}          // 只流最终回答
done           {answer, route, conversation_id, assistant_message_id, expert_statuses}
error          {code, message, request_id}
```

### 17.2 端口

| 服务 | 端口 |
|---|---|
| Gateway | 8080 |
| Coordinator | 8090 |
| MCP | 8091 |
| Memory | 8092 |
| Data | 8093 |
| Safety | 8094 |
| Training | 8095 |
| General | 8096 |
| PostgreSQL | 5432 |
| RabbitMQ | 5672 / 15672 |
| Frontend | 5173 |

### 17.3 路由关键词初始表

```text
data:     积分 排名 记录 商品 优惠券 订单
safety:   疼 伤 受伤 能不能 风险 禁忌
training: 计划 训练 怎么练 安排 强度
general:  其他
```

关键词表只作为第一层规则；后续用评测数据调整。

### 17.4 服务间调用清单

```text
Coordinator -> Memory: lease/context/messages/memory/knowledge/archive
Coordinator -> Data: query
Coordinator -> Safety: review
Coordinator -> Training: plan
Coordinator -> General: answer
Data -> MCP: business tools
Training -> Memory: memory/knowledge
Safety -> Memory: memory/knowledge
General -> Memory: memory/knowledge
Memory -> PostgreSQL/RabbitMQ
MCP -> Java Gateway
```

### 17.5 设计决策记录

| 决策 | 选择 | 原因 |
|---|---|---|
| 服务边界 | 6 服务 | 独立部署、独立评测、Memory 单一数据所有者 |
| 主链路通信 | 同步 HTTP | SSE、超时、错误回传可控 |
| 异步通信 | RabbitMQ + outbox | 解耦记忆抽取/摘要/审计/评测 |
| 数据库 | 共享 PG，Memory 独占 | 避免拆库成本，同时保证单写入方 |
| 知识库 | 迁入 Memory Service | 只有 Memory 访问 `yuedong_agent` |
| 部署 | Compose 先行 | 单机可落地，K8s 兼容 |
| 路由 | 规则优先 + LLM 兜底 | 降低延迟和成本 |
| 通用问答 | 独立 General Expert | 不与计划角色混用，避免 prompt/职责污染 |
| 安全 | Safety 一票否决 | 伤病场景优先安全 |
```
