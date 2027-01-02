# 悦动（Yuedong）AI 运动教练（v2.1）架构设计

`yuedong-coach 2.1`（位于 `agent/`，监听 `:8090`）是**无状态、真流式、基于 MySQL 8 + Redis 7 持久层与确定性安全护栏**构建的 AI 运动教练服务。在保留「单进程轻量引擎、零外置向量库、零 Agent 侧 MQ」优势的基础上，v2.1 将原本地 Markdown 沙箱全面升级为可水平扩展的无状态架构，并用「数据库驱动的延迟加载工具目录 + 白名单工具结果外置回查」取代了手工规则路由。

---

## 1. 身份信任、回源防误杀与优雅停机边界

- **入站鉴权**：所有 `/agent/**` 请求经 `yuedong-gateway (:8080)` 校验 JWT 与吊销水位线后转发，[auth.py](../agent/app/auth.py) 仅信任网关注入的 `X-User-Id / X-Username / X-User-Role`。
- **出站隔离与回源防误杀**：AI 教练不直连业务四库或业务 Redis；所有实时业务查询与写入均经 [gateway_client.py](../agent/app/gateway_client.py) 透传当前用户 `Authorization: Bearer ...` 回调网关 `:8080`（连接池默认扩容至 `200 / 50`），**大模型全程不可见用户凭证**。仅当请求携带用户 Bearer Token 时附加 `X-Internal-Source-Token`，网关以常量时间比对放行边缘 IP 防洪（仍受 JWT 与用户级限流约束，且在转发下游前强制剥离该头防泄露）。
- **多实例优雅停机排水（[server.py](../agent/app/server.py)）**：收到退出信号后先置 `draining=True` 令 `GET /agent/health` 返回 `503`，等待默认 **20 秒**预摘流宽限期（供 Nginx/K8s 摘除实例），再停止接收新连接并等待在途 SSE 收尾（默认 ≤60 秒；`compose.yaml` 配置 `stop_grace_period: 95s`）。

---

## 2. 无状态存储架构（MySQL 8 `yuedong_coach` + Redis 7）

动态记忆、会话、确认票据与工具注册表全量迁出本地磁盘，由 Alembic 迁移脚本（`agent/alembic/versions/0001`~`0005`）托管。本地仅保留只读静态知识库 `agent/knowledge/`（14 份领域文档 / 60 个结构化切片）；Trace v1 埋点（[trace.py](../agent/app/observability/trace.py)）默认输出至 `stdout` 结构化 JSON（可选 `file / both`，不写核心 MySQL，支持中文无空格贴连手机号/身份证脱敏）。

### （1）MySQL 8 独立库 `yuedong_coach`（14 张 InnoDB + `utf8mb4` 表，[models.py](../agent/app/db/models.py)）

所有时间列统一使用 `DATETIME(3)` 并写入 `UTC_TIMESTAMP(3)` / `UTC_DATE()`（禁止 `NOW()`）：

| 类别 | 表名 | 核心职责与设计要点 |
|---|---|---|
| **用户档案与课表** | `coach_health` | 静态权威层：基础画像、器械列表、已确认伤病与禁用动作（AI 严禁直接修改） |
| | `coach_health_proposal` | AI/后台提取的待确认健康与器械变更提案（同部位与纯器械变更自动合并去重） |
| | `coach_plan` | 当前周期训练课表（`items` 支持绑定 `user_sport_id`，与 Java 打卡记录两轮精确对账） |
| **长期记忆与防复活** | `coach_note` | 长期手记统一落表（4 封闭类型 `profile/feedback/goal/episode` + `active/retired` 状态），`MEMORY.md` 索引实时渲染（≤30 行 / ≤2000 字） |
| | `coach_user_meta` | 维护 `notes_revision` 乐观锁版本号，防止后台整理并发覆盖用户手动编辑 |
| | `coach_rejected_note` | 近 30 天用户主动撤销/遗忘/删除手记黑名单，后台 Stage 2 硬拦截复活 |
| | `coach_stage1_pending` | Stage 1 单会话抽取候选草稿（`uk_user_conv` 幂等去重） |
| | `coach_stage1_failed` | Stage 2 连续失败 3 次的毒丸死信表（刻意不设 `(user_id, conv_id)` 唯一键，不锁死同会话后续提取） |
| **会话与垂直分表** | `coach_conversation` | 会话主表：标题、`incognito` 无痕开关、`last_seq`、`mode_start_seq`、`extract_watermark`、`/compact` 滚动折叠摘要与 `compact_until_seq` |
| | `coach_message` | 消息窄热表：LLM 上下文构建只查本表（绝不 JOIN 副表）；含 `uk_conv_client_msg` 幂等、`incognito` 隔离、`elapsed_ms`、`trace_id`、`feedback` |
| | `coach_message_extra` | 消息垂直副表：仅当 `steps / notices / action_cards / usage_json` 非空时写入，避免热路径扫大 JSON |
| **确认卡与工具治理** | `coach_action_ticket` | L2 敏感操作确认票据状态机（900s TTL，含 `attempt` 围栏与 `pt1.*` 购买令牌 checkpoint 持久化） |
| | `coach_tool_registry` | 数据库驱动的工具元数据目录（`eager / deferred` 挂载模式、`short_desc`、`full_schema`、`role_scope`、`allow_incognito`、`enabled`、`sort_order`） |
| | `coach_tool_result` | 白名单工具结果外置表：绑定 `message_id` 与未压缩上下文同生共死（无按时间 TTL），随 `/compact`、切无痕与删会话同步物理清理 |

### （2）Redis 7 协调层（`yuedong:coach:*`，[redis_client.py](../agent/app/db/redis_client.py)）

硬纪律：**严禁缓存 `coach_health` / `coach_plan` / `coach_note` 权威档案**，Redis 仅承担锁、队列、配额与防连点短缓存：
- **前台能力（Redis 故障 Fail-Open）**：单会话生成锁 `gen:{uid}:{cid}`（`NX EX 200` + Lua 验值删锁，冲突返回 `409 CONVERSATION_BUSY`）、脏用户入队 `dirty_users` ZSET + `dirty_ver:{uid}`（7d）、开场脉搏 3 秒防连点缓存 `pulse:{uid}`。
- **后台能力（Redis 故障 Fail-Closed）**：单用户 Worker 互斥锁 `worker:lock:{uid}`（`NX EX 70`）、每日冷扫集群单活锁 `worker:daily_sweep_lock`（`3600s`）、每用户每日 Stage1/Stage2 配额 `quota:{s1|s2}:{uid}:{yyyyMMdd}`（48h）。

### （3）严格隔离与无痕模式（`incognito=true`）
- **输入门禁**：[sandbox.py](../agent/app/workspace/sandbox.py) 强制校验 `user_id / conv_id / slug` 合法性；所有表查询严格绑定 `user_id`。
- **无痕双向隔离**：普通模式只读 `incognito=0` 消息，在「普通 → 无痕 → 普通」切换后完整保留此前普通消息与压缩摘要；无痕模式不读不写 `HEALTH / PLAN / MEMORY / notes`、禁止落盘 `/compact`、跳过后台记忆抽取、仅读取当前无痕段（`seq > mode_start_seq`），并在工具目录渲染与执行层物理隐藏所有 `allow_incognito=False` 工具。

---

## 3. 核心运行引擎

### （1）零 Token 开场脉搏（`GET /agent/pulse`，[pulse.py](../agent/app/engine/pulse.py)）
打开教练页面即触发，**不调用大模型（0 Token、<100ms）**：经 `asyncio.gather` 6 路并发拉取 Java 网关实时状态（今日积分、签到日历、近 7 天打卡、待付订单、赛季排名、用户资料），结合 `coach_plan` 两轮精确对账、待审批健康提案与待确认 L2 票据，生成顶部状态条与最多 **5 颗智能快捷胶囊**。默认经 Redis `pulse:{uid}` 缓存 3 秒防连点，支持 `?force=1` 强制刷新。

### （2）DeepSeek Prefix KV Cache 四层上下文与滚动 `/compact`（[context_builder.py](../agent/app/engine/context_builder.py)、[compactor.py](../agent/app/engine/compactor.py)）
严格按 **静 → 半静 → 只追加历史 → 队尾动态** 四层组装，护住多轮对话与工具循环的前缀缓存：
1. **L1 绝对静态前缀**：固定系统守则 `COACH_POLICY` + 按 `(sort_order ASC, tool_name ASC)` 稳定渲染的 `deferred` 极简工具目录（无动态参数，同权限用户全平台共享前缀缓存）；
2. **L2 会话内半静态工作区快照**：`<user_workspace_data>` 包裹 `HEALTH + PLAN + MEMORY`（无痕跳过；已移除跨会话 `session_summaries`；对注入正文统一转义 `<user_workspace_data>` 嵌套/变体标签并先截断内层再封口防逃逸）；
3. **L3 只追加历史区**：可选 `/compact` 折叠摘要 + 按序追加的未折叠消息。支持前端按钮（`POST /agent/conversations/{id}/compact`）、对话输入 `/compact` 及逼近条数墙/扣除固定前缀后 85% 剩余预算墙自动触发滚动压缩，替代每轮 `pop(0)` 滑窗；摘要明确禁止保留实时数值、`tr_*` 句柄与业务 ID；
4. **L4 队尾动态注入**：`[当前时间: YYYY-MM-DD HH:MM]` + 可选 `[可回查历史工具存档：tr_xxx(...)]` 极简句柄列表，仅追加到最后一条用户消息末尾而不破坏 L1~L3 缓存。

### （3）真逐 Token 流式编排器、只读并发与超时治理（[orchestrator.py](../agent/app/engine/orchestrator.py)）
- 单轮最多执行 `agent_max_steps = 8` 轮 Tool Calling；同一模型返回多个**只读工具调用时自动并发执行**（`asyncio.gather`）。
- 强制 **180 秒单轮总超时**（`chat_turn_timeout_seconds`）+ **200 秒会话生成锁** + **5 秒善后落盘超时止损**（`chat_persist_timeout_seconds`）：超时推送 `TURN_TIMEOUT` 并落盘 `status=timeout`，客户端断流经 `asyncio.shield` 落盘 `status=aborted`，确保释放会话锁不卡死前端。
- SSE 输出 **7 类事件帧**：`start` · `delta` · `tool` · `notice`（L1 轻写回执）· `action_card`（L2 待确认卡片）· `done` · `error`。

---

## 4. 数据库驱动延迟加载、4 道确定性 Hook 与 L2 确认闭环

### 数据库驱动的 `eager / deferred` 工具体系（17 业务工具 + 3 元工具，[tool_store.py](../agent/app/tools/tool_store.py)、[registry.py](../agent/app/tools/registry.py)）

服务启动时通过 `INSERT IGNORE` 幂等同步内置工具至 `coach_tool_registry`（不覆盖运维手动调整的启停或描述）；扩容新工具或热启停均无需修改 `COACH_POLICY`：

| 分层 | 挂载方式 | 工具清单与权限（L0 只读 / L1 轻写 / L2 需确认卡） |
|---|---|---|
| **元工具 (3)** | 常驻（按策略挂载） | `get_tool_doc`(L0，按权限查完整 Schema)、`run_tool`(L0/L1/L2 中转，禁递归)、`read_tool_result`(L0，读取白名单外置结果) |
| **`eager` 核心包 (6)** | 默认直挂 `tools` | `get_coach_snapshot`(L0，无痕不可见)、`get_leaderboard_gap`(L0)、`check_in_today`(L1)、`create_my_sport`(L1)、`propose_sport_record`(L2)、`search_knowledge`(L0) |
| **`deferred` 记忆包 (6)** | 极简目录 + 按需加载（无痕双层禁用） | `read_note`(L0)、`search_notes`(L0)、`save_note`(L1)、`forget_note`(L1)、`update_plan`(L1)、`propose_health_update`(L2) |
| **`deferred` 商城包 (4)** | 极简目录 + 按需加载 | `search_gear_and_deals`(L0)、`calc_best_deal`(L0)、`get_my_orders_and_coupons`(L0)、`propose_shop_action`(L2) |
| **`deferred` 管理包 (1)** | 极简目录 + 仅 `ADMIN` 可见与调用 | `admin_audit_overview`(L0) |

相比全量直挂 17 工具，默认 `deferred` 模式每轮仅挂载 9 个工具（6 核心 + 3 元工具），静态工具定义 Token 税下降约 **58%**（实测见 [eval-report.md](eval-report.md)）。

### 4 道确定性安全 Hook（[hooks.py](../agent/app/engine/hooks.py)）
1. **`check_plan_against_health` + 课表运动名强一致门禁**：写课表前展开同义高冲击动作族并按转折词二次切分扫描禁忌动作，命中直接打回迫使模型同轮重排；通过后再实时核对 `/api/sport/my-types`，等值命中自动绑定 `user_sport_id`，遇未建运动且 `allow_unmatched=false` 时返回 `needsUserDecision=true` 交由用户决定（不设 `blocked` 避免污染 Trace 安全指标）。
2. **`validate_note_content`**：拦截提示词注入（含 `<user_workspace_data>` 边界标签逃逸）、动态业务账本（积分/排名/订单号/Token）、隐私（含中文无空格贴连手机号、邮箱、身份证）以及缺少 `why` 和 `how_to_apply` 的 `feedback` 笔记。
3. **`evaluate_sport_duration` + `check_sport_record_batch`**：硬卡单次 `1~21600` 秒（6 小时）、确定性计算每 10 分钟 1 分阶梯与每日 100 分上限；签发打卡确认卡前执行 3 层防绕过拦截（用户原话超 6h 擅自截断、单调用同运动拆单、同轮跨调用累计拆单）。
4. **`validate_tool_result_recall`（Pre-Read Hook + 源头白名单裁剪，[tool_result_store.py](../agent/app/workspace/tool_result_store.py)）**：
   - 严格 Default-Deny 白名单：仅静态 4 工具（`search_knowledge / get_tool_doc / read_note / search_notes`）按 `full` 落表，半静态 3 工具（`search_gear_and_deals / get_coach_snapshot / get_my_orders_and_coupons`）入库前强制裁剪为 `skeleton`（剔除价格、库存、积分、排名、签到与支付状态），强实时与写工具绝不入表；
   - 回查时校验 `ref_id` 格式、无痕模式与 `mode_start_seq` 边界、`compact_until_seq` 折叠边界、注册表启停/角色权限，以及手记类快照的 `notes_revision` 版本一致性（手记一旦变更即作废旧快照）。

### L2 Action Ticket 人机确认闭环（[ticket_store.py](../agent/app/actions/ticket_store.py)）
覆盖 **8 类敏感写操作**：`sport_record_create`（支持自动补建运动）、`sport_record_delete`、`health_update`（支持伤病与器械增删）、`coupon_receive`、`order_create`（下单前强制实时回查价格与库存，支持一键先领券再下单）、`order_pay`、`order_cancel`、`seckill_order`。
- 状态机：`pending → executing → succeeded / cancelled / failed / expired`（900 秒过期，`attempt` 围栏防重复并发确认）。
- **防伪购买令牌与超时复用**：`coupon_receive`、`order_create`（领券下单）与 `seckill_order` 执行前先调网关签发后端 HMAC `pt1.*` 购买令牌并立即 checkpoint 落盘；网络超时重试时复用同一令牌穿过售罄挡板时间窗验签命中幂等查询，收到明确业务拒单（`biz_code` 非空）则清空缓存令牌以供下次重签。

### 双模式混合知识检索（Hybrid RAG，[retriever.py](../agent/app/rag/retriever.py)、[embedder.py](../agent/app/rag/embedder.py)、[reranker.py](../agent/app/rag/reranker.py)）
- **结构化分块与父上下文回捞**：14 份领域文档 / 60 个结构化切片；超长小节（>1200 字）按句子边界 overlap（120 字）与 Markdown 表头保留拆分子块，召回后支持 **Small-to-Big 父上下文回捞**（上限 2400 字）与同父去重。
- **双模式生产检索（移除本地假向量与本地模型依赖）**：
  - **`bm25`（离线默认与外部 API 异常自动降级）**：纯 `jieba` 精确词元 + 英文/数字字段加权 Okapi BM25（过滤高噪停用词、去掉单字补充），零冷启动、亚毫秒延迟；
  - **`hybrid_api_rerank`（线上真混合，原生异步 `asearch()` / `httpx.AsyncClient` 非阻塞并发）**：BM25 + 外部 OpenAI 兼容 Embedding API（静态切片按目录指纹与模型名原子落盘缓存，进程重启零重编码；适配阿里云百炼 `text-embedding-v4` 10 条批次上限）→ RRF 融合 → **条件触发外部 Rerank API**（适配 `/rerank`、阿里云百炼 `qwen3-rerank` `/compatible-api/v1/reranks` 与 `gte-rerank`；双路 Top-1 一致、稠密分差充足且词法/语义均高置信时跳过精排省延迟，灰区/分歧强制送精排）。
- **双重拒答防线**：高危医疗/处方药剂量调整意图在任何检索与外部 HTTP 请求前 **0ms 前置短路拒答**（`check_out_of_scope_intent`）+ 绝对置信度拒答门控（默认阈值 `0.34`，280 题双模式实测见 [eval-report.md](eval-report.md)）。

---

## 5. 后台两阶段 Map-Reduce 增量记忆生命周期（[lifecycle.py](../agent/app/workspace/lifecycle.py)）

取代旧版全目录轮询，升级为 **Redis 增量脏队列 + 有界并发池 + MySQL 扫漏 + 每日冷扫** 混合架构：
- **增量调度与容错**：每次非无痕对话写入后经 Lua 原子登记至 Redis `dirty_users` ZSET（并递增 `dirty_ver` 防竞态）；常驻协程每 **300 秒**拉取到期用户（闲置 ≥20 分钟且超水位线新增 ≥2 轮用户消息），在 `asyncio.Semaphore(4)` 有界并发池与 **单用户 60 秒超时熔断**下执行（每用户持有 Redis 分布式锁 + 每日 Stage1/Stage2 配额，Redis 不可用时 Fail-Closed）；叠加每 **30 分钟** MySQL 扫漏补偿与每日低峰集群单活冷扫（过期手记退休、过期票据与黑名单清理）。
- **Stage 1（Map）**：透传快通道已保存/淡出注记与近 30 天 `coach_rejected_note` 拒绝清单，抽取候选手记与 `health_signals`（伤病与长期器械变更仅入 `coach_health_proposal` 合并去重待审批，绝不直写 `coach_health`），落表 `coach_stage1_pending`。
- **Stage 2（Reduce）**：合并前检索长尾相关手记完整正文防盲写覆盖，结合 `notes_revision` 乐观锁防并发踩写；每条过 `validate_note_content` 且代码层硬拦截 30 天拒绝清单防复活；区分确定性跳过与瞬时故障，连续失败 3 次移入 `coach_stage1_failed` 毒丸隔离；超额或过期手记按衰减公式优雅退休（保留 `pinned` 置顶项）：
  `score = ln(used_count + 1) * 0.5^(days_since_used / 30) - 0.08 * age_months`（排名 >30 且连续 45 天未引用自动退休）。

---

## 6. 全量 HTTP / SSE 接口清单（[main.py](../agent/app/main.py)）

| 方法 | 路径 | 职责 |
|---|---|---|
| `GET` | `/agent/health` · `/agent/pulse` | 存活/排水探针（`draining` 或 DB 异常返 503） / 零 Token 开场脉搏（支持 `?force=1`） |
| `POST` | `/agent/chat/stream` · `/agent/chat` | 真流式 SSE 对话（支持 `/compact`、180s 超时与 409 忙碌保护） / 同步版 |
| `POST/GET` | `/agent/actions/{ticket_id}/confirm` · `/agent/actions/pending` | 确认或取消 L2 票据 / 查询待确认票据 |
| `GET/POST/PATCH/DELETE` | `/agent/conversations[/{id}][/messages[/{seq}/feedback]]` | 会话 CRUD、无痕切换、消息游标分页与点赞/点踩 |
| `POST` | `/agent/conversations/{id}/compact` | 手动触发会话上下文滚动压缩并同步清理已折叠消息的 `coach_tool_result` |
| `GET/PUT/POST` | `/agent/workspace/health` · `/health/proposals/{id}` · `/plan` | 健康与器械档案读写、健康提案审批、课表读写与 ID 优先两轮对账 |
| `GET/PATCH/DELETE` | `/agent/workspace/notes[/{slug}]` | 查看活跃与退休手记、编辑/置顶/从退休区恢复/删除（删除写入 30 天黑名单） |
| `GET` | `/agent/tools` | 查看当前用户可见的 `coach_tool_registry` 工具清单与渲染后的延迟加载目录 |
| `PUT/PATCH` | `/agent/admin/tools/{tool_name}` | 【管理员】在线新增/更新工具元数据或热启停单个工具（无需改系统提示词） |
