# 悦动（Yuedong）AI 运动教练 v2.0 架构设计

`yuedong-coach 2.0`（位于 `agent/`，监听 `:8090`）是单进程、真流式、基于用户级 Markdown 沙箱工作区构建的 AI 运动教练服务。相比早期多进程 + PostgreSQL/pgvector + MCP + RabbitMQ 架构，v2.0 实现了**零外部数据库依赖、确定性安全红线拦截、更低延迟与更高缓存命中率**。

---

## 1. 身份信任与业务网关边界

- **入站鉴权**：所有 `/agent/**` 请求经 `yuedong-gateway (:8080)` 校验 JWT 与吊销状态后转发，[auth.py](../agent/app/auth.py) 仅信任网关注入的 `X-User-Id / X-Username / X-User-Role`。
- **出站隔离**：AI 教练不直连任何业务 MySQL/Redis；所有实时业务查询与写入均经 [gateway_client.py](../agent/app/gateway_client.py) 透传当前用户 `Authorization: Bearer ...` 回调网关 `:8080`，**大模型全程不可见用户凭证**。

---

## 2. 文件级 Markdown 沙箱工作区（`coach_data/`）

每个用户拥有独立目录 `agent/coach_data/users/{user_id}/`，配合全平台只读静态知识库 `agent/knowledge/`（14 份领域文档 / 60 个结构化切片：`faq.md`、`sport-rules.md`、`mall-and-seckill.md`、`training-guide.md`、`running-training.md`、`strength-training.md`、`swim-cycle-rope.md`、`flexibility-recovery.md`、`injury-prevention.md`、`nutrition-hydration.md`、`habit-psychology.md`、`special-groups.md`、`gear-selection.md`、`weather-environment.md`）：

```text
agent/coach_data/users/{user_id}/
├── HEALTH.md                        # 静态权威层：基础画像、器械、已确认伤病红线（YAML Frontmatter + Markdown）
├── health_proposals.json            # AI/后台提取的待确认健康变更提案（AI 严禁直接修改 HEALTH.md）
├── PLAN.md                          # 业务桥接层：当前周训练课表（与 Java 打卡记录实时对账）
├── MEMORY.md                        # 派生索引缓存：自动重建的活跃笔记目录（硬限 ≤30 行 / ≤2000 字）
├── _meta.json                       # 笔记引用遥测（usedCount/lastUsedAt）、抽取水位线、近期会话摘要
├── _tickets.json                    # L2 敏感操作确认票据状态机（900s TTL，24h 清理）
├── _stage1/{conv_id}.json           # 后台 Stage 1 单会话抽取中间产物
├── notes/{slug}.md                  # 活跃长期笔记（4 封闭类型：profile / feedback / goal / episode）
├── retired/{slug}.md                # 优雅退休笔记回收站（过期或 45 天未引用，可一键恢复）
└── conversations/
    ├── index.json                   # 会话列表索引（标题、incognito 无痕开关、/compact 摘要、taskState 多轮候选商品态）
    ├── {conv_id}.jsonl              # 单会话消息追加流（一行一条 JSON，断流落盘为 aborted）
    └── {conv_id}.feedback.json      # 逐条消息点赞/点踩反馈
```

### 四层隔离与并发保护（[sandbox.py](../agent/app/workspace/sandbox.py)）
1. **路径防穿越门禁**：`safe_join(user_id, *parts)` + `validate_conv_id / validate_slug` 解析真实路径后强制校验位于用户沙箱根目录内，彻底阻断 `../` 越权。
2. **POSIX 原子落盘**：`atomic_write_text / atomic_write_json` 先写 `.tmp` → `flush + os.fsync` → `os.replace`，进程异常退出绝不产生半截损坏文件。
3. **双层异步并发锁**：每用户 `asyncio.Lock`（`user_lock`）保护文件写串行；每会话 `(user_id, conv_id)` 生成锁防并发提问互相踩写。
4. **无痕模式隔离（`incognito=true`）**：不读不写 `HEALTH / PLAN / MEMORY / notes`，跳过后台记忆抽取，并在工具层物理卸载全部 `MEMORY_TOOLS`。

---

## 3. 核心运行引擎

### （1）零 Token 开场脉搏（`GET /agent/pulse`，[pulse.py](../agent/app/engine/pulse.py)）
用户打开教练页面即触发，**不调用大模型（0 Token、<100ms）**：通过 `asyncio.gather` 6 路并发拉取 Java 网关实时状态（今日积分、连签、近 7 天打卡、待付订单、赛季排名、用户资料），结合本地 `PLAN.md` 自动对账、未审批健康提案与待确认 L2 票据，生成顶部状态条与最多 **5 颗智能快捷胶囊**。

### （2）DeepSeek Prefix KV Cache 分层上下文（[context_builder.py](../agent/app/engine/context_builder.py)）
严格按 **静 → 半静 → 只追加历史 → 队尾动态** 四层组装，最大化多轮对话与工具循环的前缀缓存命中率：
1. **L1 绝对静态前缀**：固定系统指令 `COACH_POLICY`（无任何动态字段），全平台共享；
2. **L2 会话内半静态工作区快照**：`<user_workspace_data>` 包裹 `HEALTH.md + PLAN.md + MEMORY.md + 最近 2 条会话摘要`（无痕模式跳过）；
3. **L3 只追加历史区**：可选 `/compact` 压缩摘要 + 按序追加的对话记录（超预算仅从头部整对丢弃，绝不改写已有前缀）；
4. **L4 队尾动态注入**：`[当前时间: YYYY-MM-DD HH:MM]` 与可选的 `[会话商品上下文：候选 #1/#2 ...]` 拼在队尾最后一条用户消息内而非 System Prompt 头部，在不破坏前缀缓存的前提下精准消除多轮指代歧义。

### （3）真逐 Token 流式编排器（[orchestrator.py](../agent/app/engine/orchestrator.py)）
单次请求最多执行 **`agent_max_steps = 8` 轮** Tool Calling，客户端断流时经 `asyncio.shield` 将半截回答以 `aborted` 落盘。SSE 输出 **7 类事件帧**：
`start` · `delta` · `tool` · `notice`（L1 轻写回执）· `action_card`（L2 待确认卡片）· `done` · `error`。

---

## 4. 渐进式工具挂载、确定性 Hook 与 L2 确认闭环

### 4 大工具包（共 17 工具，[registry.py](../agent/app/tools/registry.py)）
| 工具包 | 动态挂载条件 | 工具列表与权限等级（L0 只读 / L1 轻写 / L2 需确认票据） |
|---|---|---|
| `CORE_TOOLS` (6) | 常驻 | `get_coach_snapshot`(L0)、`get_leaderboard_gap`(L0)、`search_knowledge`(L0)、`check_in_today`(L1)、`create_my_sport`(L1)、`propose_sport_record`(L2) |
| `MEMORY_TOOLS` (6) | 非无痕模式（`incognito` 物理裁剪） | `read_note`(L0)、`search_notes`(L0)、`save_note`(L1)、`forget_note`(L1)、`update_plan`(L1)、`propose_health_update`(L2) |
| `SHOP_TOOLS` (4) | 多轮上下文路由（[router.py](../agent/app/tools/router.py)：扩展商城词 + 会话 `taskState` 候选商品与指代延续 + 轻量语义兜底 + 显式取消/切话题自动退出） | `search_gear_and_deals`(L0)、`calc_best_deal`(L0)、`get_my_orders_and_coupons`(L0)、`propose_shop_action`(L2) |
| `ADMIN_TOOLS` (1) | `identity.is_admin == True` | `admin_audit_overview`(L0) |

### 3 道确定性 Pre-Write 安全 Hook（[hooks.py](../agent/app/engine/hooks.py)）
- **`check_plan_against_health`**：写 `PLAN.md` 前扫描每天 `sport / note` 与总说明 `notes`，对比 `HEALTH.md` 的 `forbidden_actions`（按标点切句并跳过含 `避免/不要/禁止/改为` 等否定词的短句）；命中禁忌直接阻断落盘并返回冲突项与 `safe_alternatives`，迫使模型在**同一轮内自动重排合规课表**。
- **`validate_note_content`**：拦截提示词注入、实时动态账本（积分/排名/订单号/Token/PII），以及缺少 `why` 和 `how_to_apply` 的 `feedback` 笔记。
- **`evaluate_sport_duration` + `check_sport_record_batch`**：硬卡单次 `1~21600` 秒（6 小时），确定性计算每 10 分钟 1 分阶梯与每日 100 分上限；并在签发打卡确认卡前做三层确定性防绕过拦截（同调用同运动合并拆单、同轮跨调用累计拆单、用户原文超 6 小时擅自截断）。

### L2 Action Ticket 人机确认闭环（[ticket_store.py](../agent/app/actions/ticket_store.py)）
覆盖 **8 类敏感写操作**：`sport_record_create`（支持自动补建运动）、`sport_record_delete`、`health_update`、`coupon_receive`、`order_create`（支持一键先领券再下单，复用 `ticketId` 作为 Java 订单 `requestId` 幂等键）、`order_pay`、`order_cancel`、`seckill_order`。
- 状态机：`pending → executing → succeeded / cancelled / failed / expired`（900 秒过期）。
- 用户点击确认调 `POST /agent/actions/{ticketId}/confirm` 后，由确定性 Python 代码直接执行（**<150ms，零 LLM 延迟**；异步领券路径轮询结果累计等待可能长于 150ms）。

### 混合知识检索（Hybrid RAG，[retriever.py](../agent/app/rag/retriever.py)）与自动化评测（[run_eval.py](../agent/evals/run_eval.py)）
- **五策略可插拔检索管道**：按 Markdown 二级标题结构化分块（14 份文档 / 60 切片，小节标题统一为“用户问句 + 检索关键词”），默认运行 `hybrid_rerank`——并行执行 **字段加权 Okapi BM25** 与 **语义向量检索**，通过 **RRF（k=60）** 融合后再做交叉特征精排，并附带结构化引用 `[文件名 § 小节]`。
- **可复现评测基线**：[eval-report.md](eval-report.md) 记录了多轮工具路由（`full / keyword / context`）、5 策略 RAG 消融与真实 DeepSeek 端到端评测（任务完成率、工具选对率、参数正确率、TTFT、Token 消耗）的实测对照结果。

---

## 5. 后台两阶段 Map-Reduce 闲置记忆整理（[lifecycle.py](../agent/app/workspace/lifecycle.py)）

FastAPI `lifespan` 常驻协程每 **300 秒** 扫描用户目录，对满足「非无痕 + 闲置 ≥20 分钟且 ≤30 天 + 超水位线新增 ≥2 轮用户消息」的会话异步整理：
1. **Stage 1（Map）**：逐会话抽取候选笔记、1 句话 `session_summary` 与潜在 `health_signals`（**伤病信号仅写入 `health_proposals.json` 待审批，绝不直写 `HEALTH.md`**），落盘 `_stage1/{conv_id}.json`。
2. **Stage 2（Reduce）**：结合现有 `MEMORY.md` 执行 `add / update / retire` 合并（每条过 `validate_note_content`），重建 `MEMORY.md`，并按引用衰减公式对超额或过期笔记优雅退休至 `retired/`（保留 `pinned` 置顶项）：
   `score = ln(used_count + 1) * 0.5^(days_since_used / 30) - 0.08 * age_months`（排名 >30 且连续 45 天未引用自动退休）。

---

## 6. 全量 HTTP / SSE 接口清单（[main.py](../agent/app/main.py)）

| 方法 | 路径 | 职责 |
|---|---|---|
| `GET` | `/agent/health` · `/agent/pulse` | 存活探针 / 零 Token 开场脉搏 |
| `POST` | `/agent/chat/stream` · `/agent/chat` | 真流式 SSE 对话（支持 `/compact`） / 同步版 |
| `POST/GET` | `/agent/actions/{ticketId}/confirm` · `/agent/actions/pending` | 确认或取消 L2 票据 / 查询待确认票据 |
| `GET/POST/PATCH/DELETE` | `/agent/conversations[/{id}][/messages[/{seq}/feedback]]` | 会话 CRUD、无痕切换、消息游标分页与点赞/点踩 |
| `GET/PUT/POST` | `/agent/workspace/health` · `/health/proposals/{id}` · `/plan` | 健康档案读写、健康提案审批、课表读写与对账 |
| `GET/PATCH/DELETE` | `/agent/workspace/notes[/{slug}]` | 查看活跃与退休笔记、置顶/从退休区恢复/删除 |
