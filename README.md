# 悦动 · 运动打卡与积分平台

面向运动爱好者的运动打卡与积分平台：记录运动、获得积分、每日签到、赛季总榜、运动产品与优惠券。

## 技术栈

- Java 17 + Spring Boot 3.2
- Spring Cloud 2023 + Spring Cloud Alibaba 2023
- Nacos 注册中心
- OpenFeign
- RabbitMQ
- MyBatis-Plus + MySQL 8
- Redis
- Spring Security + JWT
- Vue 3 + Vite + Element Plus
- FastAPI + DeepSeek OpenAI 兼容接口（AI 教练）
- PostgreSQL 16 + pgvector（Agent 会话、长期记忆、知识库，HNSW 索引）
- MCP Python SDK（工具服务，Streamable HTTP）
- aio-pika + 事务性 outbox（Agent 事件发布/消费，死信队列兜底）

## 服务

| 服务 | 端口 | 职责 |
|---|---|---|
| `yuedong-gateway` | 8080 | 网关、JWT 校验、角色校验、路由 |
| `yuedong-user` | 8081 | 用户、登录、注册、内部用户查询 |
| `yuedong-sport` | 8082 | 运动类型、积分规则、运动记录、审核 |
| `yuedong-points` | 8083 | 积分、签到、赛季总榜、榜单重建 |
| `yuedong-product` | 8084 | 运动产品、优惠券、订单、模拟支付 |
| `yuedong-agent` | 8090 | Coordinator：FastAPI AI 教练、DeepSeek、SSE、规则路由、对外 `/agent/**` |
| `yuedong-mcp` | 8091 | MCP 只读工具服务，知识检索经 Memory Service 代理 |
| `yuedong-memory` | 8092 | Memory Service：会话、消息、长期记忆、归档与记忆任务 worker，唯一访问 `yuedong_agent` 库 |
| `yuedong-data` | 8093 | Data Expert：积分、排名、记录、商品等只读查询 |
| `yuedong-safety` | 8094 | Safety Expert：伤病、风险、限制与安全否决 |
| `yuedong-training` | 8095 | Training Expert：结构化训练计划 |
| `yuedong-general` | 8096 | General Expert：寒暄、一般健身问答与路由兜底 |
| `yuedong-web` | 5173 | Vue 3 + Element Plus 前端 |
| `yuedong-rabbitmq` | 5672 / 15672 | RabbitMQ 3-management：Agent 事务性 outbox 事件总线，管理端 15672 |

## 架构

```text
Browser
  |
  v
yuedong-gateway :8080
  |-- /api/auth, /api/user       -> yuedong-user   :8081 -> yuedong_user
  |-- /api/sport, /api/admin/... -> yuedong-sport  :8082 -> yuedong_sport
  |-- /api/points, /api/boards   -> yuedong-points :8083 -> yuedong_points
  |-- /api/products, /api/orders -> yuedong-product:8084 -> yuedong_product

yuedong-agent :8090（Coordinator，FastAPI）
  |-- DeepSeek OpenAI 兼容接口（SSE 流式）
  |-- 规则路由：data / general / safety / training / memory
  |-- 内部 HTTP（X-Internal-Token）--> yuedong-memory :8092
  |                                      |-- 会话、消息、摘要、长期记忆、归档
  |                                      |-- 记忆任务 worker（抽取/摘要/维护/归档）
  |                                      |-- PostgreSQL + pgvector（yuedong_agent）
  |                                      |-- knowledge_chunk 向量检索
  |                                      |-- complete 写 agent_outbox -> publisher（异步）
  |                                      |-- consumer <- RabbitMQ -> 记忆抽取/摘要（幂等）
  |-- 内部 HTTP --> yuedong-data    :8093 -> MCP / Java Gateway
  |-- 内部 HTTP --> yuedong-safety   :8094 -> Memory Service
  |-- 内部 HTTP --> yuedong-training :8095 -> Memory Service / DeepSeek
  |-- 内部 HTTP --> yuedong-general :8096 -> DeepSeek
  |-- MCP Client --(Streamable HTTP)--> yuedong-mcp :8091
                                           |-- 只读工具
                                           |-- httpx -> Gateway

Nacos：服务注册发现
RabbitMQ：运动记录 -> 积分异步链路；Agent 事务性 outbox -> 事件消费（失败转入 DLQ）
Redis：登录限流、积分日上限、签到 BitMap、赛季总榜 ZSet
MySQL：业务微服务一服务一库
PostgreSQL + pgvector：Agent 会话、摘要、长期记忆与知识库（只有 Memory Service 直连）
可观测性：X-Request-Id 贯穿调用链，各服务 /health、/ready、/internal/metrics，
Memory 另有 /internal/outbox/stats
```

## 页面预览

| 登录 | 首页 |
|---|---|
| ![登录](docs/images/login.png) | ![首页](docs/images/dashboard.png) |

| 运动记录 | 运动商城 |
|---|---|
| ![运动记录](docs/images/sport-records.png) | ![商城](docs/images/mall.png) |

| AI 教练 |
|---|
| ![AI 教练](docs/images/assistant.png) |

## 本地中间件

统一目录：`D:\DevTools\middleware`

| 组件 | 地址 |
|---|---|
| Nacos | http://127.0.0.1:8848/nacos/ |
| RabbitMQ | 127.0.0.1:5672 |
| RabbitMQ 管理端 | http://127.0.0.1:15672/ |
| Redis | 127.0.0.1:6379 |
| MySQL | 127.0.0.1:3306 |
| PostgreSQL + pgvector | 127.0.0.1:5432 |

启动脚本：

```bat
D:\DevTools\middleware\start-all.bat
```

说明见 `D:\DevTools\middleware\README.md`。

Agent 的 Phase 3 outbox 复用同一套 AMQP 地址（5672/15672）：已有本地 RabbitMQ 就直接用；
没有时用 Docker 容器 `yuedong-rabbitmq`（创建命令见下方“AI 教练 Agent”启动步骤），两者择一。

## 数据库

数据库统一使用 `yuedong_` 前缀：

- `yuedong_user`
- `yuedong_sport`
- `yuedong_points`
- `yuedong_product`

建表脚本：[docs/sql/yuedong-schema.sql](docs/sql/yuedong-schema.sql)

## 设计文档

- [Code Wiki（代码级文档）](docs/code-wiki/README.md)
- [需求分析与设计](docs/悦动-运动打卡与积分平台-需求分析与设计.md)
- [微服务详细设计](docs/悦动-微服务详细设计.md)
- [接口文档](docs/悦动-接口文档.md)
- [数据库设计](docs/悦动-数据库设计.md)
- [前端设计](docs/悦动-前端设计.md)
- [AI 教练 Agent 设计](docs/悦动-AI教练Agent设计.md)

## 启动

### 1. 中间件

```bat
D:\DevTools\middleware\start-all.bat
```

确保 Nacos 8848、RabbitMQ 5672、Redis 6379、MySQL 3306、PostgreSQL 5432 正常。

### 2. 数据库

```bash
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/yuedong-schema.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/fix-encoding.sql
mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/phase2-seed.sql
```

### 3. 后端

先打包：

```bash
mvn -DskipTests package
```

按顺序启动：

```bash
java -jar yuedong-user/target/yuedong-user-1.0.0.jar
java -jar yuedong-sport/target/yuedong-sport-1.0.0.jar
java -jar yuedong-points/target/yuedong-points-1.0.0.jar
java -jar yuedong-product/target/yuedong-product-1.0.0.jar
java -jar yuedong-gateway/target/yuedong-gateway-1.0.0.jar
```

### 4. 前端

```bash
cd yuedong-web
npm install
npm run dev
```

访问 http://127.0.0.1:5173

也可以直接双击根目录 `start-services.bat` 启动四个 Java 服务、网关、Agent 的 Memory/MCP/Data/General/Safety/Training/Coordinator 七个进程和前端。

### Swagger

各服务启动后可直接访问：

- 用户：http://127.0.0.1:8081/swagger-ui/index.html
- 运动：http://127.0.0.1:8082/swagger-ui/index.html
- 积分：http://127.0.0.1:8083/swagger-ui/index.html
- 商品：http://127.0.0.1:8084/swagger-ui/index.html

### 冒烟测试

```bash
bash scripts/smoke-test.sh
```

### AI 教练 Agent

```bash
# 1. 启动 PostgreSQL + pgvector（Docker Desktop 需先运行）
docker run -d --name yuedong-postgres -p 5432:5432 \
  -e POSTGRES_USER=yuedong \
  -e POSTGRES_PASSWORD=yuedong123 \
  -e POSTGRES_DB=yuedong_agent \
  -v D:/DevTools/middleware/postgres/data:/var/lib/postgresql/data \
  pgvector/pgvector:pg16

# 2. 启动 RabbitMQ（Phase 3 outbox 事件链路需要；管理端 15672）
# 已用 D:\DevTools\middleware 自带 RabbitMQ 的可跳过，地址同为 127.0.0.1:5672，二者择一
docker run -d --name yuedong-rabbitmq -p 5672:5672 -p 15672:15672 \
  rabbitmq:3-management

cd agent
copy .env.example .env
# 编辑 .env：填写 DEEPSEEK_API_KEY 与 POSTGRES_* 连接
# 当前 DeepSeek 兼容接口使用 DEEPSEEK_MODEL=deepseek-flash
uv sync
uv run alembic upgrade head
uv run python scripts/ingest.py
uv run python scripts/pgvector_smoke.py

# 终端 1：Memory Service :8092（唯一访问 yuedong_agent 库，进程内跑记忆任务 worker）
# .env 保持 RABBITMQ_ENABLED=true 才会写 agent_outbox 并启动 publisher/consumer；
# 没有 RabbitMQ 时改为 false，会回退到 agent_job 进程内任务
uv run uvicorn services.memory.main:app --host 127.0.0.1 --port 8092

# 终端 2：MCP 工具服务 :8091
uv run python -m app.mcp_server

# 终端 3：Data Expert :8093（业务只读查询，用户 JWT 只在这里使用）
uv run uvicorn services.data.main:app --host 127.0.0.1 --port 8093

# 终端 4：General Expert :8096（寒暄与通用问答，不访问 MCP）
uv run uvicorn services.general.main:app --host 127.0.0.1 --port 8096

# 终端 5：Safety Expert :8094（伤病/风险判断，只读记忆与知识库）
uv run uvicorn services.safety.main:app --host 127.0.0.1 --port 8094

# 终端 6：Training Expert :8095（结构化训练计划）
uv run uvicorn services.training.main:app --host 127.0.0.1 --port 8095

# 终端 7：Coordinator :8090（对外 /agent/**）
uv run uvicorn app.main:app --host 127.0.0.1 --port 8090
```

启动顺序必须是 Memory Service → MCP → Data → General → Safety → Training → Coordinator：Coordinator 的健康检查与会话接口都依赖 Memory Service，Data Expert 依赖 MCP 工具，对话时的路由与专家调用才需要 Data/General/Safety/Training 在线。七个进程共用 `.env` 里的 `INTERNAL_TOKEN`（本地默认 `dev-internal-token`），每个进程可用 `SERVICE_NAME` 标识自己的身份（`coordinator` / `memory` / `mcp` / `data` / `general` / `safety` / `training`）。

Phase 1 路由：规则命中 `data` 走 Data Expert，`general` 走 General Expert。
Phase 2 路由：`training` 先并行调用 Data + Safety，再由 Training 生成计划；
Safety 一票否决；Coordinator 对最终计划做禁用动作检查。
Phase 3 事件：`RABBITMQ_ENABLED=true` 时，`complete` 在写助手消息的同一事务里插入 `agent_outbox`，
Memory 进程内的 publisher 按 `OUTBOX_POLL_SECONDS` 轮询、按 `OUTBOX_BATCH_SIZE` 批量发布到
`agent.events` fanout 交换机；consumer 消费 `agent.events.memory` 后执行记忆抽取与摘要，
`agent_event_consumed` 保证同一 `eventId` 只处理一次。发布失败按 30/60 秒退避（前两次），
达到 `OUTBOX_MAX_ATTEMPTS`（默认 3）标记 `failed`；消费连续失败 3 次转入死信队列 `agent.events.dlq`
（消息体带 `error` 便于排查）。开关为 false 时回退到 `agent_job` 进程内任务，行为与 Phase 2 一致。
可观测性：各服务 `/health` 只表示进程存活、`/ready` 才探测依赖；
`X-Request-Id` 由入口生成或沿用并回写到响应头，经 Coordinator → 专家 → Memory 全链路透传；
各服务都提供 `/internal/metrics`（进程内计数器），Memory 额外提供 `/internal/outbox/stats`
（按状态统计积压）；两个内部接口都要求 `X-Internal-Token`。
Data Expert 内部通过 MCP / Gateway 取只读业务数据，General Expert 只调 DeepSeek，两者都不直接访问 `yuedong_agent` 库；Safety/Training 通过 Memory 只读接口取用户档案与长期记忆。

Agent 的 `/agent/**` 现在通过网关访问，网关校验 JWT 后注入 `X-User-Id`，Agent 不再信任前端直接传的用户身份。前端 Vite 的 `/agent` 代理已指向网关 8080。

也可以直接执行 `agent\start-agent.bat`，会按 Memory Service → MCP → Data → General → Safety → Training → Coordinator 的顺序启动七个进程。

前端入口：http://127.0.0.1:5173/assistant

冒烟验证（服务都已启动后执行，不调用 LLM、不创建真实消息）：

```bash
cd agent
# Phase 0：会话、记忆、归档与健康检查
uv run python scripts/phase0_smoke.py
# Phase 1：Memory/Data/General 健康 + 空会话创建/删除，仍不触发任何 LLM 调用
uv run python scripts/phase1_smoke.py
# Phase 2：五个内部服务 + Coordinator 健康 + 空会话创建/删除，同样不调用 LLM
uv run python scripts/phase2_smoke.py
# Phase 3：五个服务 /health 与 /ready、Coordinator 健康与就绪、X-Request-Id 回显、
# /internal/metrics、/internal/outbox/stats、RabbitMQ 管理端 15672
# 前置：Memory 以 RABBITMQ_ENABLED=true 启动，RabbitMQ 容器在线
uv run python scripts/phase3_smoke.py
```

会话生成租约（抢占/续租/释放/旧 token 失效）的行为由 `agent/tests/services/test_memory_api.py` 覆盖，原来的 `scripts/lease_smoke.py` 直连数据库、且依赖已改为字典的 `PreparedChat`，已删除维护。

工具选择评测：

```bash
cd agent
uv run python eval/run_eval.py
```

当前评测结果：6/6 通过。

接口：

- `POST /agent/chat`：同步返回完整回答（兜底/调试用）
- `POST /agent/chat/stream`：SSE 流式返回，事件依次为 `start -> tool -> delta -> done`
- `GET /agent/health`：返回 `status`（`UP` / `DEGRADED`）、`model`、`llm_configured`、`memory`（`UP` / `DOWN`）；Memory Service 探测使用 2 秒短超时，失败只降级不拖垮自身
- `GET /agent/conversations`：当前用户会话列表
- `POST /agent/conversations`：新建空会话，返回会话对象（前端先拿 id 再发消息）
- `GET /agent/conversations/{id}/messages`：历史消息分页
- `PATCH /agent/conversations/{id}`：重命名
- `DELETE /agent/conversations/{id}`：软删除 → 后台归档 → 归档成功后清理会话正文（长期记忆保留）
- `POST /agent/conversations/{id}/archive`：手动触发归档，返回 `jobId` 供前端轮询
- `GET /agent/conversations/{id}/archive`：查询最新归档快照元数据，没有记录时返回 404
- `GET /agent/memories`：查看当前用户长期记忆
- `POST /agent/memories/forget-preview`：用自然语言查找待忘记忆候选，不直接删除
- `DELETE /agent/memories/{id}`：删除某条长期记忆

内部可观测接口（Agent 相关进程，`/internal/**` 需 `X-Internal-Token`）：

- `GET /health`：存活探针，不触达依赖，进程能响应即 `UP`
- `GET /ready`：就绪探针，Memory 执行 `SELECT 1`，Coordinator 再探 Memory 内部健康
- `GET /internal/metrics`：进程内计数器快照，各服务均提供，如 `http_requests_total|{标签}`
- `GET /internal/outbox/stats`：`agent_outbox` 按状态计数，用于判断 publisher 是否推进

### P0 会话记忆

- 对话默认保存到 PostgreSQL `yuedong_agent`，由 Memory Service（:8092）独占读写，Coordinator 只做代理与 LLM/工具编排
- 每次请求加载最近 12 条消息作为上下文，支持多轮连续对话
- 会话归属只认网关注入的 `X-User-Id`，跨用户访问返回 404
- 同一会话并发生成返回 409，`client_message_id` 防重复提交
- 会话生成使用租约锁：`generation_token` 标识持有者，30 秒心跳续租，90 秒未续租才允许接管；旧持有者不能写入或释放新锁
- 前端 AI 教练页支持新建、切换、重命名、删除会话，刷新后加载历史

### P1 长期记忆与压缩

- 回答完成后异步抽取稳定事实（偏好、约束、目标、画像）
- 代码层校验：类型/键名/置信度/动态数据/敏感信息白名单
- 长期记忆写入 `agent_memory`，`vector(512)` + HNSW 余弦索引
- 记忆身份使用 `canonical_key`（如 `profile.name`），`memory_key` 保留模型原始命名；`agent_memory_key_alias` 把别名映射到统一身份，昵称/姓名类统一到 `profile.name`
- 抽取上下文 = 全量 active key（最多 200）+ 相关 10 条 value + 最近 5 条 value，不再只塞最近 20 条完整记忆
- 每轮按当前问题检索 top-k 记忆，带日期/类型注入上下文；以用户当前说法为准
- forget 候选召回：精确 key/别名/value 优先，再用 pg_trgm/向量兜底；歧义时只返回候选，不自动删多条
- 每 8 条消息异步生成结构化摘要，写入 `agent_conversation_summary` 并版本化
- 上下文 = 长期记忆 + 会话摘要 + 摘要后的最近消息，按字符预算裁剪
- `agent_job` 使用 `FOR UPDATE SKIP LOCKED` 抢占任务，失败退避重试
- `agent_memory_decision` 记录每次保存/跳过/删除决策，便于审计
- 前端“记忆”抽屉支持查看和删除长期记忆

### P2 维护与归档

- 记忆抽取支持 `ttl_days`，到期由维护任务标记为 `expired`
- 检索记录 `access_count / last_accessed_at`，按语义 + 新鲜度 + 频率 + 置信度重排
- 长期未访问记忆每月衰减 10% 置信度，最低保留 0.30
- 同类型、key 有共同词且余弦相似度 ≥ 0.94 的记忆自动合并，旧值标记 `superseded`
- 记忆身份支持 `canonical_key + 别名表`；存量数据用 `agent/scripts/backfill_canonical_keys.py` 回填，冲突时保留 winner、旧行标记 `superseded`
- 会话归档为 JSONL.gz + manifest，带 SHA-256 校验和
- 归档后端支持 `local` 和 `s3`（S3/MinIO/OSS 兼容）
- 删除会话自动投递归档任务；空闲 7 天的会话也会被归档
- 只有“删除会话”触发的归档会在成功后清理正文：消息、摘要、会话内任务、抽取审计和会话主记录；归档元数据/文件与长期记忆保留
- 空闲归档、手动归档只生成快照，不清理数据库
- 归档默认保留 365 天，过期由维护任务删除对象并标记 `deleted`
- 周期任务：记忆维护每小时、记忆合并每 6 小时

归档接口：

- `POST /agent/conversations/{id}/archive`：手动触发归档
- `GET /agent/conversations/{id}/archive`：查看归档元数据

本地归档目录：`agent/data/archive`。S3 配置见 `.env.example` 的 `ARCHIVE_BACKEND / S3_*`。

Agent 首期只读工具（全部由 MCP Server 提供）：

- 今日积分
- 当前排名
- 最近运动记录
- 积分规则
- 商品搜索
- pgvector 知识库检索（HNSW）

RAG 使用 `BAAI/bge-small-zh-v1.5` 中文向量模型（fastembed ONNX，无需 torch），知识库 28 个分块。首次运行会下载约 90MB 模型到 `agent/data/models`；默认通过 `HF_ENDPOINT=https://hf-mirror.com` 走国内镜像，网络可用时可留空使用 HuggingFace 官方源。

> `.env`、`.venv`、`agent/data/` 都在 `.gitignore` 中；不要把 API key 提交到 Git。

### 本地账号

- 管理员：`admin / admin123`
- 普通用户：`user / user123`

## Agent 多服务 Compose（Phase 4）

把 Agent 侧的七个进程、PostgreSQL + pgvector、RabbitMQ 收进一套 Compose 编排：
`memory`、`mcp`、`data`、`safety`、`training`、`general`、`coordinator` + `postgres` + `rabbitmq`，
七个 Python 服务共用同一个镜像 `yuedong-agent:p4`，只是启动命令、端口和 `SERVICE_NAME` 不同。

### 一键启动

```bat
copy .env.compose.example .env.compose
:: 可选：填写 DEEPSEEK_API_KEY；不填也能启动，LLM 相关专家会降级
compose-up.bat
```

或手动执行：

```bash
docker compose --env-file .env.compose up -d --build
```

`compose-up.bat` 会自动在 `.env.compose` 缺失时从 `.env.compose.example` 复制一份，
然后 `up -d --build` 并打印 `docker compose ps`。

### 端口与网络

只有三个入口暴露到宿主机：

| 服务 | 宿主机端口 | 说明 |
|---|---|---|
| Coordinator | 8090（`COORDINATOR_HOST_PORT`） | 对外 `/agent/**`、`/health`、`/ready` |
| PostgreSQL + pgvector | 5432（`POSTGRES_HOST_PORT`） | 本机已有 PG 时改成 55432 等空闲端口 |
| RabbitMQ | 5672 / 15672（`RABBITMQ_PORT` / `RABBITMQ_MANAGEMENT_PORT`） | 管理端 guest/guest |

Memory(8092)、MCP(8091)、Data(8093)、Safety(8094)、Training(8095)、General(8096)
只在 Compose 内部网络 `agent-net` 上按服务名互相访问（如 `http://memory:8092`），不映射到宿主机，
因此不会与本机 `start-services.bat` 起的同名端口冲突。

### 边界说明

- Java 业务服务（gateway/user/sport/points/product）与 Vue 前端不在本 Compose 内，
  仍按上文“启动”章节在本机运行。
- `GATEWAY_BASE_URL` 默认 `http://host.docker.internal:8080`（Compose 已为容器加 `extra_hosts`），
  Data Expert 查询积分、排名、运动记录、商品时需要宿主机 Gateway 可访问；Gateway 不可用时
  其余服务仍能启动，只是业务数据类问题会失败。
- 不填 `DEEPSEEK_API_KEY` 时，依赖 LLM 的专家走降级回答，路由与健康检查照常。

### 冒烟验证

服务起来并 healthy 后执行（不调用 LLM、不创建真实消息）：

```bash
python scripts/phase4_smoke.py
# 端口改过时：
# COORDINATOR_URL=http://127.0.0.1:18090 COMPOSE_ENV=.env.compose python scripts/phase4_smoke.py
# 使用了自定义 project 名（docker compose -p xxx）时，再带 COMPOSE_PROJECT=xxx
```

脚本检查 Coordinator `/agent/health`、`/ready`、`X-Request-Id` 回显，用
`docker compose ps --format json` 判断九个服务是否 running/healthy，最后 `docker compose restart coordinator`
并等待 60 秒内重新 ready；任何一项不过输出 FAIL 并返回 1。

本次已在 `yuedong-agent-p4` project 上实测：九个容器全部 healthy，Memory 重启后
Coordinator `/ready` 自动恢复；RabbitMQ 主队列与 DLQ 均为 0 条。测试使用
`POSTGRES_HOST_PORT=55432`、`RABBITMQ_PORT=55672`、`COORDINATOR_HOST_PORT=18090`，
避免与本机已有中间件冲突。

### 停止

```bat
compose-down.bat
:: 或
docker compose --env-file .env.compose down
:: 连数据卷一起删除（会丢 PG 数据与归档）
docker compose --env-file .env.compose down -v
```

### CI

- `.github/workflows/agent-ci.yml`：`agent/**`、`compose.yaml`、`.env.compose.example` 变更时
  在 ubuntu 上跑 `uv sync --frozen`、`pytest`、`compileall` 和 `docker compose config` 校验。
- 本地等价入口：`bash scripts/ci.sh`（自动选择 `agent/.venv/Scripts/python.exe`、
  `agent/.venv/bin/python` 或 `uv run`）。

### K8s 兼容

- 所有配置通过环境变量注入（见 `compose.yaml` 的 `x-common-env`），无写死的宿主机地址；
- 七个 Python 服务无状态，`/health` 为存活探针、`/ready` 为就绪探针，可直接映射成
  `livenessProbe` / `readinessProbe`；
- 依赖顺序用 `depends_on: condition: service_healthy` 表达，迁移到 K8s 时由探针与重试替代；
- 归档默认写本地卷（`agent_archive`），生产可切 `ARCHIVE_BACKEND=s3` 指向对象存储；
- 镜像不依赖宿主机路径，`pgdata` / `rabbitmq_data` / `agent_models` / `agent_archive`
  在 K8s 里对应 PVC。
- 当前镜像以 root 运行、命名卷默认 root 属主；迁 K8s 时应设置
  `securityContext.runAsNonRoot` / `fsGroup`，或改用对象存储与只读模型卷。
- `extra_hosts: host.docker.internal` 只对 Docker 有效；K8s 中应把 Gateway 换成一个
  Service DNS，或通过 Ingress/外部地址访问。
- Java 业务服务、Gateway、Vue 前端仍不在本 Compose；`GATEWAY_BASE_URL` 只是把
  Data 的业务查询指向宿主机 Gateway，不代表 Java 已容器化。
- Compose 里的 PostgreSQL 密码 `yuedong123`、RabbitMQ `guest/guest` 都是本地开发默认值，
  生产必须改成 Secret/环境变量注入。

## 开发状态

- [x] 需求分析与总体设计
- [x] 微服务详细设计
- [x] 接口文档
- [x] 数据库设计与 DDL
- [x] 本地 MySQL/PostgreSQL/Redis/Nacos/RabbitMQ 环境
- [x] 微服务骨架：gateway/user/sport/points
- [x] 登录、JWT、USER/ADMIN 权限
- [x] 运动记录 + RabbitMQ 积分
- [x] 积分日上限 + 积分流水
- [x] 签到 + 总榜 + 个人排名
- [x] 管理端积分规则 + 记录审核
- [x] Vue 3 前端
- [x] 本地联调
- [x] 商品/优惠券/订单
- [x] 模拟支付
- [x] 商品和优惠券管理端
- [x] 订单取消与超时回补
- [x] 内部接口 token 保护
- [x] Gateway Redis 简单限流
- [x] 榜单重建分布式锁
- [x] 管理端赛季页面
- [x] Swagger 与冒烟测试脚本
- [x] FastAPI AI 教练 Agent
- [x] PostgreSQL + pgvector 知识库（HNSW）
- [x] bge-small-zh 中文向量检索
- [x] DeepSeek OpenAI 兼容工具调用
- [x] SSE 流式输出 + 前端逐字渲染
- [x] MCP Server 工具化，Agent 通过 MCP Client 调用
- [x] Agent 会话持久化、历史加载与用户隔离（P0，PostgreSQL）
- [x] pgvector HNSW 长期记忆索引与 ANN 检索验证
- [x] P1 长期记忆抽取、校验、写入与跨会话注入
- [x] P1 结构化会话摘要与上下文压缩
- [x] P1 agent_job 异步任务 Worker（SKIP LOCKED + 重试）
- [x] P1 前端记忆抽屉与删除
- [x] P2 记忆 TTL、访问统计与检索降权
- [x] P2 置信度衰减与相似记忆合并
- [x] P2 JSONL.gz 对象存储归档、校验和与过期清理
- [x] P2 周期维护任务与手动/删除归档
- [x] Agent 会话库 Alembic 迁移
- [x] Agent 工具选择评测 6/6
- [x] 多 Agent Phase 0：Memory Service 独立进程（8092），Coordinator 只做编排
- [x] 多 Agent Phase 1：规则 + LLM 路由，Data Expert（8093）、General Expert（8096），safety/training 单 Agent 兜底
- [x] Phase 1 smoke：Memory/Data/General 健康检查与会话接口（不调用 LLM）
- [x] 多 Agent Phase 2：Safety Expert（8094）、Training Expert（8095），training 路由并行 Data+Safety，Safety 一票否决，Coordinator 最终禁用动作检查
- [x] Phase 2 smoke：五个内部服务 + Coordinator 健康检查与会话接口（不调用 LLM）
- [x] 多 Agent Phase 3：事务性 outbox + RabbitMQ 发布/消费，`agent_event_consumed` 幂等，失败退避与 DLQ
- [x] 多 Agent Phase 3：`X-Request-Id` 全链路透传，`/health`、`/ready`、`/internal/metrics`、`/internal/outbox/stats`
- [x] Phase 3 smoke：健康/就绪、请求 ID 回显、指标、outbox 统计与 RabbitMQ 管理端（不调用 LLM）

## P0/P1 工程边界

- 网关 JWT 校验、ADMIN 角色校验
- 内部 `/internal/**` 接口使用 `X-Internal-Token`
- 登录接口按 IP 5 次/分钟限流，普通 API 120 次/分钟
- 订单支持取消，取消后回补库存、退还优惠券
- 超过 30 分钟未支付订单自动取消
- 积分日上限 Redis Lua 原子扣减
- RabbitMQ 消费重试 + 死信队列
- 榜单重建 Redis 分布式锁
- 运动记录/积分/优惠券/订单唯一索引兜底幂等
- 记忆抽取异步执行，失败不阻塞聊天；用户可查看/删除长期记忆
- 记忆按 `user_id` 隔离，向量检索强制过滤用户
- 敏感记忆目前未做字段级加密，生产环境需补充
- 归档上线前需配置对象存储私有桶与生命周期规则；本地归档已实测，S3 适配器需按实际 OSS/MinIO 配置联调
- 记忆合并只做同类型、key 有共同词的保守合并，避免把“晨跑/夜跑”误合并
- Agent 事件消费按 `eventId` 幂等，重复投递不会重复抽取记忆；DLQ 只落盘不自动重放，需人工确认后重投
- outbox 长期 `pending` 说明 broker 不可达，先查 RabbitMQ 与 `RABBITMQ_URL`，再查 publisher 日志；可用 `uv run python scripts/outbox_redrive.py` 把 failed 重置为 pending

## Gitee

https://gitee.com/jiangnanxiaxiaoyu/yuedong.git
