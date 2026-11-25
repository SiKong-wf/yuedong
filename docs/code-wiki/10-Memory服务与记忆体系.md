# 10 · Memory 服务与记忆体系

## 1. 模块定位

Memory Service（8092）是 `yuedong_agent` PostgreSQL 的**唯一访问方**，负责：

- 会话与消息的读写（含软删除、重命名、分页）；
- 生成租约（同一会话同时只允许一轮生成）；
- L1 上下文构建（长期记忆 + 摘要 + 最近消息）；
- L2 长期记忆：抽取、校验、合并、衰减、遗忘、版本历史；
- 会话摘要；
- 知识库入库与检索（pgvector）；
- 会话归档（gzip JSONL + manifest）；
- 后台任务 worker（`agent_job`）与可选的事件运行时（outbox + consumer）。

## 2. 入口与生命周期

`services/memory/main.py`：

```python
lifespan:
  memory_worker_enabled -> 启动 worker_loop()
  rabbitmq_enabled      -> 启动 EventRuntime（publisher + consumer）
  knowledge_ingest_on_startup -> 后台任务 rag_service.ingest()
  yield
  finally: 依次停止 runtime、worker、ingest
```

挂载：

- `/health`：进程存活；
- `/ready`：执行 `SELECT 1`；
- `/internal/metrics`：内部指标；
- `/internal/outbox/stats`；
- 六个业务路由（均要求 `X-Internal-Token`）。

## 3. 代码结构

```text
agent/services/memory/
├── main.py            # FastAPI 入口 + lifespan
├── api_chat.py        # /internal/chat/prepare|complete|release
├── api_context.py     # /internal/context
├── api_lease.py       # /internal/lease/acquire|renew|release
├── api_memory.py      # 会话/消息/记忆/归档/遗忘
├── api_knowledge.py   # /internal/knowledge/search
├── api_events.py      # /internal/outbox/stats
└── schemas.py         # 请求体模型

agent/app/memory/
├── models.py            # ORM 模型
├── repository.py        # Conversation/Message 仓储 + 租约
├── memory_repository.py # 记忆 upsert/search/list
├── context.py           # L1 上下文
├── extractor.py         # 记忆抽取 + 白名单校验
├── summarizer.py        # 会话摘要
├── jobs.py              # worker_loop/process_job
├── job_repository.py    # claim/complete/fail/periodic
├── maintenance.py       # 过期/衰减/归档清理/空闲归档
├── consolidation.py     # 相似记忆合并
├── forget.py            # 自然语言遗忘候选
├── canonical.py         # canonical_key 解析
├── archive_service.py   # 归档快照
├── cleanup.py           # 归档后清正文
├── events.py            # 事件处理与消费幂等
├── event_runtime.py     # 运行时装配
├── event_broker.py      # RabbitMQ 连接
├── event_consumer.py    # 消费者 + DLQ
├── outbox_repository.py # outbox/消费登记
└── outbox_publisher.py  # outbox 发布
```

## 4. 数据模型（PostgreSQL）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `agent_conversation` | id(varchar32), user_id, title, status(idle/generating), generating_at, generation_token, message_count, last_message_at, deleted_at | 会话；软删除 + 生成锁状态位 |
| `agent_message` | id, conversation_id, user_id, seq, role, content, status, steps_json, model, prompt_tokens, completion_tokens, client_message_id | 消息；`uk(conversation_id, client_message_id)` |
| `agent_conversation_summary` | conversation_id, user_id, version, covered_until_seq, summary_json | 摘要版本 |
| `agent_memory` | user_id, canonical_key, memory_key, memory_type, value, confidence, version, status, embedding vector(512), valid_from, expires_at, access_count, last_accessed_at, source_* | 长期记忆 |
| `agent_memory_history` | memory_id, user_id, version, value, confidence, source_* | 历史版本 |
| `agent_memory_key_alias` | alias, canonical_key, status | 别名映射 |
| `agent_memory_decision` | message_id, user_id, action, type, key, value, confidence, sensitivity, ttl_days, reason | 抽取审计 |
| `agent_job` | type, user_id, conversation_id, payload_json, status, attempts, next_run_at | 任务队列 |
| `agent_outbox` | event_type, aggregate_id, payload_json, status, attempts, next_attempt_at | 事务性 outbox |
| `agent_event_consumed` | event_id, event_type | 消费幂等 |
| `agent_archive` | conversation_id, user_id, snapshot_version, object_key, manifest_key, message_from/to_seq, checksum, status | 归档清单 |
| `knowledge_chunk` | source, chunk_index, content, embedding vector(512) | 知识库 |

向量索引：HNSW（`m=16, ef_construction=64, vector_cosine_ops`）。

## 5. 会话与消息

### 5.1 仓储（`repository.py`）

`ConversationRepository`：

| 方法 | 说明 |
|---|---|
| `create` | 新会话（uuid、默认标题） |
| `get` | 按 `(user_id, id)` 查，过滤 `deleted_at` |
| `list` | 按最近活跃倒序，限制条数 |
| `rename` | 改标题 |
| `soft_delete` | 置 `deleted_at` 并释放租约 |
| `acquire_generation` | 抢占租约（无租约或已过期才成功），token 由调用方生成 |
| `renew_generation` | 续租，仅 token 匹配时成功 |
| `release_generation` | 只清自己 token 的租约，幂等 |

`MessageRepository`：

| 方法 | 说明 |
|---|---|
| `append` | 追加消息（自动 seq、更新会话计数/活跃时间）；可 `commit=False` 参与外层事务 |
| `recent / after_seq` | 最近 N 条 / 某序号之后 |
| `find_by_client_id` | 幂等查询，可限定 role |
| `page_before_seq` | 向前翻页 |

租约语义：`status=generating` 且 `generating_at` 超过 TTL（默认 90s）即视为陈旧，可被抢占；旧请求的写入会因 token 不匹配返回 `LEASE_LOST`。

### 5.2 prepare（`api_chat.prepare`）

```text
有 conversationId -> 归属校验，不存在 404
否则新建会话
clientMessageId 已存在 -> 409 DUPLICATE_MESSAGE
acquire_generation，失败 409 LEASE_BUSY
build_context(...)
append 用户消息（lease_token）
异常 -> release_generation 后抛出
返回 {conversation, userMessage, history, leaseToken}
```

### 5.3 complete（`api_chat.complete`）

```text
归属校验 404；generation_token != leaseToken -> 409 LEASE_LOST
助手幂等键 = clientMessageId + ":assistant"
  已存在 -> 直接回放，不重复投递任务
  键被用户消息占用 -> 改用哈希键
append 助手消息（commit=False）
_enqueue_post_chat：
  rabbitmq_enabled -> outbox(conversation.completed)
  否则 -> agent_job(memory_extract)，若 seq % N == 0 再加 summary
commit（消息与任务同事务）
```

### 5.4 release

只释放自己 token 的租约，旧 token/重复调用都返回 `{ok: true}`。

## 6. L1 上下文（`context.build_context`）

优先级：**长期记忆 > 会话摘要 > 最近消息**。

```text
取最新摘要
有摘要：取 covered_until_seq 之后的消息（默认 20 条）
无摘要：取最近 chat_recent_messages 条（默认 12）
记忆块（system）：按当前输入向量召回，双阈值过滤（distance <= 0.65 且 confidence >= 0.60）
摘要块（system）：渲染 JSON，截断 2500 字
按 chat_max_context_chars 从最旧消息开始裁剪，至少保留最后两条
```

记忆块格式：

```text
以下是系统检索到的用户历史记忆（可能不完整或过期，以用户当前说法为准）：
- [2026-11-20][constraint] 右膝有旧伤，避免深蹲
...
```

## 7. L2 长期记忆

### 7.1 召回与排序（`memory_repository.search`）

```text
SET LOCAL hnsw.ef_search / hnsw.iterative_scan=relaxed_order / enable_sort=off
候选 = top_k * 4，夹在 [12, 50]
综合得分 = 0.65 * semantic + 0.20 * recency + 0.10 * confidence + 0.05 * frequency
  semantic   = max(0, 1 - cosine_distance)
  recency    = 1 / (1 + days_since_last_access / 90)
  frequency  = min(1, access_count / 10)
取前 top_k（最多 20）
track_access=True 时更新 access_count / last_accessed_at（聊天注入）
抽取/遗忘候选必须 False，避免污染频率
```

### 7.2 写入（`upsert`）

- 逻辑身份按 `(user_id, canonical_key)`：优先复用 active 行，没有则找最近一条历史行（deleted/superseded）复活；
- `canonical_key` 为空时回退旧的 `memory_key` 精确匹配，兼容脚本/旧调用；
- 数据库层唯一约束是 `(user_id, memory_key)`（`uk_memory_user_key`），`canonical_key` 仅为普通索引；同一 canonical 只保留一条 active 行由应用层 upsert/合并保证；
- 更新时把旧值写入 history，`version+1`，状态重置 `active`，只 flush 不 commit。

### 7.3 抽取（`extractor.extract_memories`）

触发：每条助手消息一次（`memory_extract` job / outbox 事件）。

```text
校验会话/消息存在，MemoryDecision 已存在则跳过（幂等）
取该助手消息之前最近一条 user 消息，组成一轮
构造提示词：已有 key 列表 + 相关记忆 + 最近变更 + 本轮对话
chat_json 输出 {memories:[...]}
逐条校验：
  action ∈ {save,update,skip,forget}
  type ∈ {preference,constraint,goal,profile}
  key 匹配 ^[a-z][a-z0-9_]{1,63}$
  动态数据（积分/排名/库存/余额/订单号/token/密码/身份证/银行卡）拒绝
  confidence >= 0.60
  sensitivity ∈ normal/sensitive
  ttl_days >= 0 -> expires_at
resolve_canonical_key -> alias / fallback
save/update -> upsert + embedding
forget -> 召回候选并软删除（谨慎）
每轮最多处理 10 条提议
每条提议写 MemoryDecision 审计
```

### 7.4 canonical_key

`canonical.resolve_canonical_key`：

| source | 规则 |
|---|---|
| canonical | 模型直接给出带类型前缀（如 `profile.name`） |
| alias | 命中 `agent_memory_key_alias`（支持中文归一化） |
| fallback | `<type>.<ascii归一化key>`，非法/数字开头会修正 |

`memory_key` 保留首次命名用于展示/审计，`canonical_key` 才是唯一身份。

### 7.5 遗忘（`forget.resolve_forget_candidates`）

确定性优先级：

1. 模型 key / canonical key 精确匹配（score 1.0 / 0.98）
2. 别名映射后精确匹配
3. value 精确匹配
4. pg_trgm 对 key/value 模糊匹配（阈值 0.25）
5. 向量语义召回

策略：

- 0 条 → not found；
- 1 条高置信精确命中且文本有证据重叠 → 允许自动软删除（阈值 0.90）；
- 多条/模糊 → 只返回候选，用户确认后再 DELETE，绝不静默删多条。

### 7.6 摘要（`summarizer.summarize_conversation`）

```text
取最新摘要，covered = covered_until_seq 或 0
取 seq > covered 且 status=completed 的消息，最多 60 条
不足 2 条 -> 不生成
提示词：已有摘要 + 新增对话（每条截断 1200 字）
输出五字段 JSON：facts / constraints / preferences / decisions / open_questions
全空时追加一次强约束提示重试
version+1，covered_until_seq = 最后一条消息 seq
生成期间会话被删 -> 丢弃结果
```

### 7.7 合并（`consolidation`）

- 每 6 小时（`memory_consolidate_interval_seconds`）；
- 同 `memory_type`、key 有公共词元、余弦相似度 ≥ 0.94 才合并；
- winner 保留，loser 置 `superseded`，双方都写历史版本；
- winner 置信度取两者较高值并升 version。

### 7.8 衰减与过期（`maintenance`）

| 任务 | 规则 |
|---|---|
| `expire_memories` | `expires_at <= now` 的 active → expired |
| `decay_memories` | 90 天未访问且本周期未更新 → 置信度 ×0.9，下限 0.30，写历史 |
| `archive_expired` | 归档超过保留期 → 删除对象，状态 deleted |
| `archive_idle_conversations` | 空闲超过 `archive_idle_days`(7) → 投递归档任务 |

默认每小时执行一次（`memory_maintenance_interval_seconds`）。

## 8. 归档（`archive_service`）

```text
会话存在且非空
已有 ready 且覆盖到最新 seq 的快照 -> 直接复用
否则 snapshot_version + 1
生成 JSONL：首行 header（schema_version/conversation_id/user_id/title/exported_at）
           每行一条消息（正文/状态/steps/token/时间）
gzip(mtime=0) -> sha256 checksum
object_key: tenant=0/user={uid}/conversation={cid}/v{ver}/messages.jsonl.gz
manifest_key: .../manifest.json（范围/大小/校验和）
写入 agent_archive（status=ready, expires_at=now+retention）
```

删除会话：先软删除并释放租约，再投递带 `purge_after_archive` 的归档任务；worker 归档成功后才清正文（`cleanup.purge_conversation_body`）并硬删会话，长期记忆与归档文件保留。

## 9. 任务系统

### 9.1 `agent_job` 路径（RabbitMQ 关闭，默认）

`jobs.worker_loop`：

```text
启动时 requeue_stale（把上次崩溃遗留的 running 放回 pending）
每 3 秒 claim 一批（5 条）
按 type 分发：
  memory_extract
  summary
  memory_maintenance
  memory_consolidate
  archive_conversation
成功 complete；失败 fail（退避重试），单条失败不影响同批
每轮 ensure_periodic 维护/合并任务（按时间间隔 + 无在途任务去重）
```

### 9.2 Outbox 路径（RabbitMQ 开启）

```text
complete -> agent_outbox(pending, conversation.completed)
OutboxPublisher 每 outbox_poll_seconds 取 pending 批量
  发布成功 -> published
  失败 -> attempts+1，30/60/90 秒退避；超过 3 次 -> failed
EventConsumer 消费 agent.events.memory
  is_consumed 幂等
  process_event：pg_advisory_xact_lock(event_id) + 独立 work session
    conversation.completed -> extract_memories (+ 可选 summarize)
  失败原地重试 3 次 -> DLQ agent.events.dlq
```

已知限制：outbox publisher 与 consumer 的失败计数分开；DLQ 需要人工/脚本 redrive（`scripts/`）。

## 10. 内部 API 一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/internal/chat/prepare` | 前置准备 |
| POST | `/internal/chat/complete` | 落库助手消息 + 投递任务 |
| POST | `/internal/chat/release` | 释放租约 |
| POST | `/internal/lease/acquire` | 显式抢租约（调试/兼容） |
| POST | `/internal/lease/renew` | 续租 |
| POST | `/internal/lease/release` | 释放 |
| POST | `/internal/context` | 只取上下文 |
| GET | `/internal/conversations` | 会话列表 |
| POST | `/internal/conversations` | 新建会话 |
| GET | `/internal/conversations/{id}/messages` | 消息分页 |
| PATCH | `/internal/conversations/{id}` | 重命名 |
| DELETE | `/internal/conversations/{id}` | 软删除 + 归档任务 |
| POST/GET | `/internal/conversations/{id}/archive` | 手动归档/查询 |
| GET | `/internal/memories` | active 记忆列表 |
| POST | `/internal/memory/search` | 语义检索 |
| POST | `/internal/memory/forget-preview` | 遗忘候选 |
| POST | `/internal/memory/forget` | 按 id 删除 |
| DELETE | `/internal/memories/{id}` | 删除记忆 |
| POST | `/internal/knowledge/search` | 知识库检索 |
| GET | `/internal/outbox/stats` | outbox 状态统计 |
| GET | `/internal/health` | DB 健康检查 |

## 11. 注意事项

1. **所有查询必须带 user_id**：会话/记忆归属校验统一 404，防止横向越权。
2. **租约是乐观锁**：没有数据库行锁，靠 `status/generating_at` + token 比对；进程崩溃最坏等 TTL。
3. **消息与任务同事务**：`append(commit=False)` + 入队 + commit，保证重试不产生孤立消息。
4. **抽取是“提议 + 校验”**：LLM 输出不可信，白名单、动态数据过滤、置信度门槛缺一不可。
5. **记忆不是事实数据库**：动态业务数据（积分、排名、订单）不入长期记忆，回答时通过 MCP 实时查询。
