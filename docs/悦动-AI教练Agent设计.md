# 悦动 · AI 运动教练 Agent 设计

> 关联文档：[微服务详细设计](悦动-微服务详细设计.md) · [接口文档](悦动-接口文档.md) · [前端设计](悦动-前端设计.md)

---

## 1. 定位

AI 运动教练是悦动平台的只读 Agent：

- 查询今日积分、赛季排名
- 查询最近运动记录
- 查询积分规则
- 搜索运动商品
- 检索训练知识库并给建议

首期不做写操作，避免 Agent 自动修改积分、订单或用户数据。

## 2. 技术栈

- Python 3.11
- FastAPI + Uvicorn
- DeepSeek OpenAI 兼容接口（`deepseek-flash`）
- PostgreSQL 16 + pgvector（会话、记忆、知识库，HNSW 索引）
- fastembed + `BAAI/bge-small-zh-v1.5` 中文 embedding（ONNX，无需 torch）
- httpx 调用悦动 Gateway
- Vue 3 聊天页面，SSE 流式渲染

## 3. 架构

```text
Vue /assistant
  |
  v
yuedong-agent :8090 (FastAPI)
  |-- DeepSeek Chat Completions（SSE 流式）
  |-- MCP Client
        |
        v
yuedong-mcp :8091 (MCP Server, Streamable HTTP)
  |-- tools: get_today_points / get_my_rank / get_leaderboard
  |--        list_sport_records / get_sport_rules
  |--        search_products / search_knowledge
  |-- PostgreSQL + pgvector 知识库（HNSW 余弦）
  |-- httpx -> yuedong Gateway :8080（使用当前用户 JWT）
```

Agent 使用用户登录 token 调用 Gateway，不直接访问数据库，权限边界与前端一致。
token 通过 MCP 请求的 `Authorization` 头透传，不进入 LLM 上下文。

## 4. Agent Loop

```text
system prompt + user message
  -> LLM
  -> 有 tool_calls?
       执行工具
       把 observation 追加到 messages
       继续下一轮
  -> 无 tool_calls
       返回最终回答
```

约束：

- 最大 5 步
- 请求超时 30 秒
- 工具白名单
- 工具失败不编造，回答中说明
- 只读，不提供写工具

## 5. 工具

| 工具 | 数据来源 |
|---|---|
| `get_today_points` | `/api/points/today` |
| `get_my_rank` | `/api/boards/total/my-rank` |
| `get_leaderboard` | `/api/boards/total` |
| `list_sport_records` | `/api/sport/records/page` |
| `get_sport_rules` | `/api/sport/rules` |
| `search_products` | `/api/products/page` |
| `search_knowledge` | PostgreSQL + pgvector |

## 6. RAG

知识库文件：

- `agent/knowledge/sport-rules.md`
- `agent/knowledge/training-guide.md`
- `agent/knowledge/faq.md`

处理：

- 按空行和标题切块，单块最多 900 字符
- 向量模型：`BAAI/bge-small-zh-v1.5`，512 维，余弦距离
- 文档与 query 分侧编码，query 加 BGE 中文检索指令
- 模型缓存到 `agent/data/models`，首次下载默认走 `hf-mirror.com`
- 向量存 PostgreSQL `vector(512)`，HNSW 余弦索引
- 查询使用 `ORDER BY embedding <=> :query LIMIT k`，不用全表暴力排序
- 检索返回 `content/source/distance`
- 回答要求引用知识库来源

启动时自动检查并入库；也可以手动执行：

```bash
uv run python scripts/ingest.py
```

## 7. 评测

数据集：`agent/eval/questions.json`  
执行：`uv run python eval/run_eval.py`

评测维度：

- 是否调用了期望工具
- 是否出现多步工具调用
- 回答是否基于工具结果

当前结果：`6/6 passed`。

## 8. 安全边界

- Agent 只使用只读工具
- 用户 token 只存在请求上下文，不写日志
- `.env`、`.venv` 不提交 Git
- 工具不接收任意 SQL/URL
- 训练建议不替代医生或专业教练

## 9. 流式输出

`POST /agent/chat/stream` 使用 SSE，前端通过 `fetch + ReadableStream` 消费：

| 事件 | 内容 |
|---|---|
| `start` | 模型名 |
| `tool` | 即将调用的工具与参数 |
| `delta` | 回答文本增量 |
| `done` | 完整回答与全部工具步骤 |
| `error` | 失败信息 |

`POST /agent/chat` 保留为同步入口，内部复用同一套 Agent 循环，便于脚本和评测调用。

## 10. MCP 工具服务

`yuedong-mcp` 独立运行在 8091，使用 Streamable HTTP，路径 `/mcp`。

- 工具列表通过 `tools/list` 动态发现，Agent 不再硬编码工具 schema
- 用户身份从 `Authorization: Bearer <token>` 请求头读取
- Agent 每次会话建立独立的 MCP ClientSession，会话结束自动释放
- 工具异常转成 JSON 错误返回给 LLM，由模型向用户解释

```text
Agent 启动一次对话
  -> streamable_http_client(headers=Authorization)
  -> ClientSession.initialize()
  -> tools/list
  -> LLM 决定调用
  -> tools/call
  -> 把结果作为 tool message 回填
```

## 11. 会话记忆（P0）

P0 先做会话级记忆，默认保存所有对话：

- 网关新增 `/agent/**` 路由，JWT 校验后注入 `X-User-Id`；Agent 只信任该头
- PostgreSQL `yuedong_agent` 存 `agent_conversation`、`agent_message`、`agent_conversation_summary`
- `agent_memory`、`knowledge_chunk` 使用 `vector(512)` + HNSW 余弦索引
- 每次请求加载最近 12 条消息，按字符预算裁剪后拼进 LLM 上下文
- 会话归属校验失败返回 404；同一会话并发生成返回 409
- 会话生成使用租约锁：`generation_token` 标识持有者，30 秒心跳续租，90 秒未续租才允许接管
- 消息写入和锁释放都校验 token，旧请求不能覆盖新持有者的结果
- `client_message_id` 防重复提交
- 前端支持会话列表、新建、切换、重命名、删除、刷新恢复

数据边界：

- 会话和消息属于 Agent 自有数据，不写入业务库
- 不持久化 JWT；MCP 每次仍使用当前请求 token

## 12. 长期记忆与压缩（P1）

默认保存所有对话，模型决定“什么值得长期记”，代码决定“能不能记、存到哪”：

1. 回答完成后投递 `memory_extract` 任务
2. 模型输出 `save/update/skip/forget` 决策
3. 代码校验：类型、key、置信度、动态数据、敏感信息
4. 合法记忆写入 `agent_memory`，同时生成 512 维向量
5. 决策写入 `agent_memory_decision`，便于审计
6. 下一轮按当前问题检索 top-k，注入带日期的记忆块

记忆身份与抽取上下文：

- `canonical_key` 是系统统一身份（如 `profile.name`），`memory_key` 保留模型原始命名
- `agent_memory_key_alias` 维护别名到 canonical_key 的映射；姓名类 nickname / preferred_name / display_name / 昵称 / 称呼统一到 `profile.name`
- 抽取提示词包含：全量 active key（最多 200）+ 相关 10 条 value + 最近 5 条 value
- 抽取召回使用 `track_access=False`，不污染聊天访问频率
- forget 先用精确 key/别名/value，再用 pg_trgm/向量召回；多条候选只返回给用户确认，不自动删

摘要压缩：

- 每 8 条消息投递 `summary` 任务
- 模型把“上一版摘要 + 新增对话”合并为结构化 JSON
- 写入 `agent_conversation_summary`，版本递增
- 上下文 = 长期记忆 + 最新摘要 + 摘要覆盖之后的最近消息
- 按字符预算从旧到新裁剪，避免超出上下文窗口

异步任务：

- `agent_job` 表，状态 `pending/running/completed/failed`
- `claim` 使用 `FOR UPDATE SKIP LOCKED`，支持多 worker
- 失败退避重试，最多 3 次
- 进程重启时回收超时的 `running` 任务

记忆管理：

- `GET /agent/memories`（返回 canonicalKey / canonicalSource）
- `POST /agent/memories/forget-preview`（自然语言召回待忘候选）
- `DELETE /agent/memories/{id}`
- 前端“记忆”抽屉展示类型、内容、时间和来源，并支持自然语言查找候选后确认删除

## 13. 记忆维护与归档（P2）

TTL：

- 抽取结果可带 `ttl_days`
- 维护任务把 `expires_at <= now` 的 active 记忆标记为 `expired`
- 检索只取 active，过期记忆不再注入

降权：

- 每次检索更新 `access_count / last_accessed_at`
- 排序 = 语义 0.65 + 新鲜度 0.20 + 置信度 0.10 + 访问频率 0.05
- 90 天未访问的记忆每 30 天衰减 10% 置信度，最低 0.30

合并：

- 同类型、key 有共同词、余弦相似度 ≥ 0.94
- 保留置信度更高/更新的记忆，旧值 `superseded`
- 旧值写入 `agent_memory_history`

归档：

- 本地或 S3 兼容对象存储
- 每个会话一份 JSONL.gz + manifest，记录消息范围、大小、SHA-256
- 删除会话自动归档；空闲 7 天也会归档
- 只有删除会话触发的归档会在成功后清理正文：消息、摘要、会话内任务、抽取审计、会话主记录；`agent_archive` 与长期记忆保留
- 空闲归档、手动归档只生成快照，不清理数据库
- 过期归档清理对象并标记 `deleted`
- `agent_archive` 记录对象路径和保留期

周期任务：

- `memory_maintenance`：每小时
- `memory_consolidate`：每 6 小时
- 通过 `agent_job` + `SKIP LOCKED` 执行

## 14. 当前限制与下一步

1. MCP Server 目前未接入 OAuth，依赖网关 JWT 透传。
2. 写工具（创建训练计划、下单）需要二次确认和审计日志。
3. 需要补充真实用户问题集和更完整的评测指标。
4. 敏感记忆尚未做字段级加密；归档恢复接口尚未开放。
