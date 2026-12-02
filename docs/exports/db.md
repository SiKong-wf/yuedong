# 悦动 · 运动打卡与积分平台 数据库设计文档

## 1. 文档信息

| 项目 | 内容 |
|---|---|
| 项目名称 | 悦动（yuedong）· 运动打卡与积分平台 |
| 文档名称 | 数据库设计文档（MySQL + PostgreSQL/pgvector + Redis + RabbitMQ） |
| 生成日期 | 2026-11-28 |
| 文档版本 | v3.0 |
| 数据来源 | `docs/sql/yuedong-schema.sql`、`docs/sql/patch-simplify-sport.sql`、`docs/sql/phase2-seed.sql`、`docs/sql/fix-encoding.sql`、各 Java 服务 `domain/entity/*.java`、`agent/app/memory/models.py` 及 Alembic 迁移、`RedisKeys.java`、`PointsService.java`、`RabbitConfig.java`、`CouponService.java`、`OrderService.java` |
| 适用范围 | 开发、测试、DBA 建库、联调排障、运动计分与前端展示联调、Agent 记忆子系统维护 |
| 权威性说明 | 字段名、类型、默认值、索引名以 DDL 与 `models.py` 为准；DDL 与实体类不一致处集中在第 11 章「已知差异」说明，并以 DDL 为主 |

---

## 2. 目录与阅读指南

### 2.1 目录

- [1. 文档信息](#1-文档信息)
- [2. 目录与阅读指南](#2-目录与阅读指南)
- [3. 数据库总体设计](#3-数据库总体设计)
- [4. 关系总览](#4-关系总览)
- [5. MySQL 分库分表设计](#5-mysql-分库分表设计)
  - [5.1 yuedong_user（用户库）](#51-yuedong_user用户库)
  - [5.2 yuedong_sport（运动库）](#52-yuedong_sport运动库)
  - [5.3 yuedong_points（积分库）](#53-yuedong_points积分库)
  - [5.4 yuedong_product（商品/订单库）](#54-yuedong_product商品订单库)
- [6. PostgreSQL Agent 库设计](#6-postgresql-agent-库设计)
- [7. 关键设计说明](#7-关键设计说明)
- [8. Redis Key 设计附录](#8-redis-key-设计附录)
- [9. RabbitMQ 拓扑附录](#9-rabbitmq-拓扑附录)
- [10. 初始化与迁移说明](#10-初始化与迁移说明)
- [11. 已知差异与注意事项](#11-已知差异与注意事项)

### 2.2 阅读指南

| 读者 | 建议阅读顺序 |
|---|---|
| 后端开发 | 第 3、4、5 章 → 第 7 章关键设计 → 第 8、9 章 |
| DBA / 运维 | 第 3、5、6 章 → 第 8、9 章 → 第 10 章初始化 |
| Agent / 记忆子系统开发 | 第 6 章 → 7.4、7.5 → 第 9 章 Agent 事件拓扑 |
| 排障 / 联调 | 第 7 章 → 第 8 章 Redis → 第 9 章 MQ → 第 11 章已知差异 |

约定：

- 表名、字段名均使用源码中的 `snake_case` 原名，不做中文化改写。
- 「键」列中：`PK` 为主键，`UK` 为单列唯一键，`UK组合` 表示属于某个复合唯一键，`IDX` 表示普通索引首列。
- 金额字段单位统一为「分」，文档中不再逐字段重复。
- MySQL 时间字段均为 `datetime`（不带时区）；PostgreSQL 时间字段均为 `timestamptz`（带时区，应用写入 UTC）。

---

## 3. 数据库总体设计

### 3.1 存储版图

| 存储 | 库名 / 前缀 | 引擎与版本 | 承载数据 |
|---|---|---|---|
| MySQL | `yuedong_user` | MySQL 8.x / InnoDB / utf8mb4 | 账号、密码哈希、角色、状态 |
| MySQL | `yuedong_sport` | MySQL 8.x / InnoDB / utf8mb4 | 用户自定义运动、运动记录（谁、哪项运动、多久、何时提交） |
| MySQL | `yuedong_points` | MySQL 8.x / InnoDB / utf8mb4 | 积分流水账本、签到落库、赛季、榜单归档 |
| MySQL | `yuedong_product` | MySQL 8.x / InnoDB / utf8mb4 | 商品分类、商品、优惠券模板与用户券、订单与明细 |
| PostgreSQL | `yuedong_agent` + `pgvector` | PostgreSQL 15+ / pgvector | 会话、消息、摘要、长期记忆与历史、key 别名、抽取审计、后台任务、Outbox、消费幂等、归档清单、知识库切块 |
| Redis | `yuedong:` 前缀 | Redis 6+ | 运动日积分计数、签到 BitMap、赛季 ZSet、重建锁、领券锁、网关限流 |
| RabbitMQ | `yuedong.*` / `agent.*` | RabbitMQ 3.x | 运动计分/扣分事件、Agent 会话完成事件 |

MySQL 共 **13 张表**（用户 1 + 运动 2 + 积分 4 + 商品 6），PostgreSQL 共 **12 张表**，Redis 共 **10 类 key 模式**（另有 1 个榜单重建临时 key）。

> v3.0 核心变化：运动名称完全由用户创建，删除运动类型字典、积分规则、审核与挑战赛共 5 张表；积分统一按时长计算并只保留单日总上限；购物支付不返积分。

### 3.2 划分原则

1. **一服务一库**：每个微服务只直连自己的库，不跨库 JOIN、不建跨库外键。
2. **逻辑外键**：跨服务引用只保存对方的业务 id（如 `sport_points_record.sport_record_id`、`sport_order.user_id`），一致性由接口调用或 MQ 最终一致保证。
3. **账本优先**：积分、订单、优惠券等有资金/权益语义的数据采用「追加流水 + 状态字段」模型，余额与统计可由流水重建。
4. **冷热分离**：会话正文、记忆、归档分别落在 PostgreSQL 不同表；会话删除后正文清理、归档文件保留。
5. **缓存只做加速**：Redis 的日积分、签到、榜单、锁均可由 MySQL 账本重建，Redis 不作为唯一事实来源（签到当日位图除外，属「宁可少发不可重发」的取舍）。

### 3.3 字符集、排序规则与时区

- MySQL 全部库表：`CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci`，支持中文与 emoji。
- 导入必须使用 UTF-8 客户端：`mysql --default-character-set=utf8mb4 ...`；种子乱码时执行 `docs/sql/fix-encoding.sql` 修正文本字段。
- MySQL 连接串需显式 `serverTimezone=Asia/Shanghai`，业务日期按东八区自然日计算（签到、日积分上限、超时关单）。
- PostgreSQL 统一使用 `timestamptz`，应用层 `utcnow()` 写入 UTC，展示层再转东八区；避免跨时区歧义。
- Redis 中日期后缀统一为 `yyyy-MM-dd`（日计数）与 `yyyyMM`（签到月位图）。

### 3.4 命名规范

| 对象 | 规范 | 示例 |
|---|---|---|
| 库 | `yuedong_` + 业务域 | `yuedong_points` |
| 表 | 小写下划线、单数、带业务前缀 | `sport_record`、`agent_memory` |
| 字段 | 小写下划线 | `duration_sec`、`canonical_key` |
| 主键 | 统一 `id` | `id` |
| 唯一索引 | `uk_` + 语义 | `uk_user_biz`、`uk_conv_client` |
| 普通索引 | `idx_` + 查询语义 | `idx_user_start`、`idx_memory_user_type` |
| 布尔/状态 | `tinyint` 存数值，枚举值在代码常量中维护 | `status`、`source`、`points_type` |
| 金额 | 字段名含 `amount` / `price`，类型 `int`，单位分 | `pay_amount`、`discount_value` |

### 3.5 金额、时间与主键策略

**金额**：所有金额使用 `int` 存「分」，不使用 `decimal`/`float`，避免精度问题。折扣率字段（`coupon.discount_value` 且 `discount_type=2`）存整数百分比，如 `80` 表示 8 折。

**时间**：

| 语义 | 字段 | 维护方式 |
|---|---|---|
| 创建时间 | `create_time` / `created_at` | MySQL `DEFAULT CURRENT_TIMESTAMP`；PG 应用写入 UTC |
| 更新时间 | `update_time` / `updated_at` | MySQL `ON UPDATE CURRENT_TIMESTAMP`；PG 应用显式更新 |
| 业务时间 | `start_time`、`end_time`、`biz_date`、`sign_date`、`pay_time`、`close_time` | 业务写入，不由数据库默认值生成 |
| 软删除 | `deleted_at` | 非空即删除；所有查询带 `deleted_at IS NULL` |

**主键策略**：

| 策略 | 使用场景 | 表 |
|---|---|---|
| 雪花 ID（MyBatis-Plus `ASSIGN_ID`） | 高并发写入、需要全局唯一且不暴露自增量的业务主键 | `yd_user`、`sport_record`、`product`、`coupon`、`user_coupon`、`sport_order`、`sport_order_item` |
| 字典/种子固定 ID（`IdType.INPUT`） | 由初始化 SQL 指定的分类数据 | `product_category` |
| 数据库自增（`AUTO_INCREMENT`） | 流水、日志、归档、赛季等按序增长且无跨库合并需求的表 | `user_sport`、`sport_points_record`、`sport_sign_record`、`sport_season`、`sport_board` |
| UUID 十六进制字符串（32 位） | 会话 id，客户端可见且不宜连续 | `agent_conversation.id`（`uuid.uuid4().hex`） |
| BIGSERIAL / 自增 | Agent 侧消息、任务、审计、归档等 | `agent_message`、`agent_job`、`agent_memory`、`agent_memory_history`、`agent_memory_decision`、`agent_memory_key_alias`、`agent_archive`、`agent_outbox`、`knowledge_chunk` |
| 业务字符串主键 | 消费幂等 | `agent_event_consumed.event_id` |

### 3.6 一致性与幂等总览

| 场景 | 幂等键 | 落点 | 兜底方式 |
|---|---|---|---|
| 运动积分重复入账 | `(user_id, biz_key)`，`biz_key=sport:{recordId}` | `sport_points_record.uk_user_biz` | 先查后插 + 唯一索引 |
| 运动失效重复扣回 | `(user_id, biz_key)`，`biz_key=adjust:{recordId}` | 同上 | 先查后插 + 唯一索引 |
| 签到重复 | `(user_id, sign_date)` | `sport_sign_record.uk_user_date` | Redis `SETBIT` 返回值 + 唯一索引 |
| 下单重复提交 | `(user_id, request_id)` | `sport_order.uk_request_id` | 先查后插 + 唯一索引 |
| 领券重复/MQ 重投 | `user_coupon.request_id` | `user_coupon.uk_request_id` | Redis 短锁 + 唯一索引 |
| 订单号重复 | `order_no` | `sport_order.uk_order_no` | 唯一索引 |
| Agent 消息重复提交 | `(conversation_id, client_message_id)` | `agent_message.uk_conv_client` | 唯一索引 |
| Agent 事件重复消费 | `event_id` | `agent_event_consumed` 主键 + PG advisory lock | 先查后写 + 事务级锁 |
| 记忆同一事实重复写入 | `(user_id, memory_key)` 与 active 的 `(user_id, canonical_key)` | `uk_memory_user_key`、`uk_memory_user_canonical_active` | 先按 canonical 查找后 upsert，唯一索引兜底 |

> 运动记录本身不再设置客户端幂等号：每次提交都视为一条新的运动记录，积分侧以 `sport:{recordId}` 保证同一记录只入账一次。

---

## 4. 关系总览

### 4.1 MySQL 业务关系（跨库为逻辑引用）

```mermaid
erDiagram
    yd_user ||--o{ user_sport : "user_id（逻辑）"
    yd_user ||--o{ sport_record : "user_id（逻辑）"
    user_sport ||--o{ sport_record : "user_sport_id（逻辑）"
    yd_user ||--o{ sport_points_record : "user_id（逻辑）"
    yd_user ||--o{ sport_sign_record : "user_id（逻辑）"
    yd_user ||--o{ sport_order : "user_id（逻辑）"
    yd_user ||--o{ user_coupon : "user_id（逻辑）"
    sport_record ||--o| sport_points_record : "sport_record_id（逻辑）"
    user_sport ||--o{ sport_points_record : "user_sport_id（逻辑）"

    sport_season ||--o{ sport_points_record : "season_id"
    sport_season ||--o{ sport_board : "season_id"

    product_category ||--o{ product : "category_id"
    product ||--o{ sport_order_item : "product_id"
    sport_order ||--o{ sport_order_item : "order_id"
    coupon ||--o{ user_coupon : "coupon_id"
    user_coupon ||--o{ sport_order : "coupon_ids（逗号分隔，逻辑）"
```

文字关系要点：

- 用户是跨库聚合根：用户运动、运动记录、积分流水、签到、订单、用户券都只保存 `user_id`，用户库不反向保存业务数据。
- `user_sport` 与 `sport_record` 同属运动库，后者只保存 `user_sport_id`；跨库到积分流水时同样保存 `user_sport_id`，便于按运动维度汇总。
- 一条运动记录最多产生一条正向积分流水（`biz_key=sport:{id}`）；删除记录再产生一条负数调整流水（`biz_key=adjust:{id}`）。
- 结算为 0 分（时长不足 10 分钟或触达当日上限）时不写流水；前端结合时长与当日额度推断展示。
- 签到与运动积分共用 `sport_points_record` 账本；签到本身另有 `sport_sign_record` 作审计。
- 购物支付不产生积分（v3.0），订单只影响商品域，不与积分账本发生关系。
- 赛季是积分与榜单的统计周期：流水带 `season_id`，赛季结束时把 Redis ZSet 固化到 `sport_board`。
- 商品与订单是快照关系：`sport_order_item` 冻结商品名、封面、单价，商品改价不影响历史订单。
- 优惠券模板 `coupon` 与用户券 `user_coupon` 是一对多；订单通过 `coupon_ids` 记录使用的用户券 id（当前实现一次最多一张）。

### 4.2 Agent PostgreSQL 关系

```mermaid
erDiagram
    agent_conversation ||--o{ agent_message : "conversation_id"
    agent_conversation ||--o{ agent_conversation_summary : "conversation_id"
    agent_conversation ||--o{ agent_archive : "conversation_id"
    agent_memory ||--o{ agent_memory_history : "memory_id"
    agent_memory_key_alias }o--|| agent_memory : "canonical_key（逻辑）"
    agent_memory_decision }o--o| agent_memory : "applied_memory_id"
    agent_outbox }o--o| agent_event_consumed : "eventId（逻辑，消费后落表）"
```

文字关系要点：

- 一段会话包含多条消息，`seq` 在会话内从 1 递增，`message_count` 与最大 `seq` 同步。
- 摘要按 `version` 递增，`covered_until_seq` 表示摘要已覆盖到哪条消息；上下文只取 `seq` 大于该值的增量消息。
- 长期记忆是用户级数据，不随会话删除；更新/衰减/合并前把旧值写入 `agent_memory_history`。
- `agent_memory_key_alias` 把模型自由命名的 key 映射到统一身份 `canonical_key`。
- `agent_memory_decision` 是抽取审计：每次模型提议（无论写入、跳过、忘记）都留一行。
- `agent_job` 是进程内任务队列（摘要、抽取、维护、合并、归档）；`agent_outbox` 是跨进程事件出口；`agent_event_consumed` 保证事件只处理一次。
- `agent_archive` 只保存快照清单，文件实体在对象存储/本地归档目录。
- `knowledge_chunk` 与记忆表相互独立，共用同一套 512 维向量与 HNSW 参数。

---

## 5. MySQL 分库分表设计

> 本章 13 张表全部来自 `docs/sql/yuedong-schema.sql`。DDL 未建任何外键；下文「关联」均为逻辑关系。

### 5.1 yuedong_user（用户库）

#### 5.1.1 yd_user · 平台用户

| 项 | 内容 |
|---|---|
| 表名 | `yd_user` |
| 中文名 | 平台用户 |
| 归属服务 | yuedong-user |
| 用途 | 登录凭证、角色与启用状态；`role` 决定是否可访问 `/api/admin/**` |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 用户 id，雪花 ID |
| `username` | varchar(50) | 否 | 无 | UK | 登录名 |
| `password` | varchar(100) | 否 | 无 | — | BCrypt 密码哈希，任何 VO 不得返回 |
| `nickname` | varchar(50) | 是 | NULL | — | 昵称 |
| `avatar` | varchar(255) | 是 | NULL | — | 头像地址 |
| `role` | varchar(20) | 否 | `'USER'` | IDX | 角色：`USER` / `ADMIN` |
| `status` | tinyint | 否 | `1` | IDX | 状态：0 禁用、1 启用 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间 |
| `update_time` | datetime | 否 | `CURRENT_TIMESTAMP`（更新自动刷新） | — | 更新时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 按主键取用户 |
| `uk_username` | 唯一 | `username` | 登录名唯一，登录查询走唯一索引 |
| `idx_role_status` | 普通 | `role`, `status` | 后台按角色 + 状态筛选用户 |

**业务约束与枚举**

- `role` 仅允许 `USER`、`ADMIN`；`status` 仅 0/1。
- 本地种子账号：`admin/admin123`（ADMIN）、`user/user123`（USER），生产必须删除或改密。

**典型查询与索引匹配**

- 登录：`WHERE username = ?` → `uk_username`，等值命中，回表一次。
- 后台用户列表：`WHERE role = ? AND status = ?` → `idx_role_status` 联合等值。
- 按 id 查资料：主键。

---

### 5.2 yuedong_sport（运动库）

运动库只保留两张表：`user_sport`（用户自建运动）与 `sport_record`（运动记录）。

> v3.0 起删除 `sport_type`、`sport_points_rule`、`sport_record_audit`、`sport_challenge`、`sport_challenge_user`。运动名称完全由用户创建；计分规则统一为「每 10 分钟 1 分、单日 100 分上限」，固化在积分服务配置中；不再维护类型字典、积分规则、审核与挑战赛。存量运动记录与用户运动已在升级脚本中清空。

#### 5.2.1 user_sport · 用户自定义运动

| 项 | 内容 |
|---|---|
| 表名 | `user_sport` |
| 中文名 | 用户自定义运动 |
| 归属服务 | yuedong-sport |
| 用途 | 保存每个用户自己的运动项目；同一用户下名称唯一，停用后保留以回显历史记录 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | AUTO_INCREMENT | PK | 用户运动 id |
| `user_id` | bigint | 否 | 无 | UK组合/IDX | 所属用户 id |
| `name` | varchar(20) | 否 | 无 | UK组合 | 运动名称，用户自定义，同一用户下唯一 |
| `icon` | varchar(255) | 是 | NULL | — | 图标地址 |
| `status` | tinyint | 否 | `1` | IDX | 状态：0 停用、1 启用 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 运动详情与记录关联 |
| `uk_user_name` | 唯一 | `user_id`, `name` | 同一用户运动不重名 |
| `idx_user_status` | 普通 | `user_id`, `status` | 查询“我的启用运动”下拉 |

**业务约束与枚举**

- `status`：0 停用、1 启用；有历史记录时只停用不物理删除，保证 `sport_record` 仍能回显名称。
- 名称长度 1~20 字符；同一用户重复创建由 `uk_user_name` 拒绝。
- 用户删除运动时，若仍有历史记录则提示改为停用；无历史记录才物理删除。
- 系统不预置任何运动类型，新用户列表为空，由前端引导“新增我的运动”。

**典型查询与索引匹配**

- 我的启用运动：`WHERE user_id = ? AND status = 1` → `idx_user_status`。
- 名称查重/回显：`WHERE user_id = ? AND name = ?` → `uk_user_name`。

#### 5.2.2 sport_record · 运动记录

| 项 | 内容 |
|---|---|
| 表名 | `sport_record` |
| 中文名 | 运动记录 |
| 归属服务 | yuedong-sport |
| 用途 | 只记录「谁、做了哪项运动、多久、何时提交」；积分由积分服务按事件中的时长异步计算 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无（雪花 ID） | PK | 运动记录 id |
| `user_id` | bigint | 否 | 无 | IDX组合 | 用户 id |
| `user_sport_id` | bigint | 否 | 无 | IDX组合 | 用户运动 id，必须属于该用户 |
| `duration_sec` | int | 否 | 无 | — | 运动时长（秒），取值 1~21600（6 小时） |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | IDX组合 | 提交时间，也是积分业务日期来源 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 记录详情、积分反查 |
| `idx_user_time` | 普通 | `user_id`, `create_time` | 个人记录按提交时间倒序分页 |
| `idx_user_sport` | 普通 | `user_id`, `user_sport_id` | 按运动维度汇总、校验归属 |

**业务约束与枚举**

- 没有 `status`、`start_time`、`end_time`、距离、卡路里、审核、幂等号等字段；提交即可见。
- `duration_sec` 必须大于 0 且不超过 6 小时；接口层同样校验。
- 创建成功后在同一事务的 `afterCommit` 阶段发布 `sport.record.created`，携带 `recordId`、`userId`、`userSportId`、`durationSec`、`bizDate`。
- 删除为物理删除，并发布 `sport.record.invalidated` 由积分服务按原流水扣回。
- 积分不落本表；需要展示单次得分时，按记录 id 到积分流水批量反查。

**典型查询与索引匹配**

- 我的记录分页：`WHERE user_id = ? ORDER BY create_time DESC` → `idx_user_time`。
- 管理端记录分页：按 `user_id`、`create_time` 范围筛选 → `idx_user_time`。
- 校验运动归属：`WHERE user_id = ? AND user_sport_id = ?` → `idx_user_sport`。

### 5.3 yuedong_points（积分库）

#### 5.3.1 sport_points_record · 运动积分流水（积分账本）

| 项 | 内容 |
|---|---|
| 表名 | `sport_points_record` |
| 中文名 | 运动积分流水/积分账本 |
| 归属服务 | yuedong-points |
| 用途 | 所有积分变动的唯一真相；余额、今日积分、赛季榜都由流水汇总 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | AUTO_INCREMENT | PK | 积分流水 id |
| `user_id` | bigint | 否 | 无 | IDX组合 | 用户 id |
| `sport_record_id` | bigint | 是 | NULL | IDX | 运动记录 id，签到等可为空 |
| `user_sport_id` | bigint | 是 | NULL | IDX组合 | 用户运动 id，签到等可为空；用于按运动汇总与前端回显 |
| `biz_key` | varchar(80) | 否 | 无 | UK组合 | 业务幂等键：`sport:{id}`/`sign:{date}`/`adjust:{id}` |
| `points_type` | tinyint | 否 | 无 | IDX | 类型：1 运动、2 签到（含连签奖励）、3 连续签到奖励（预留）、4 调整 |
| `points` | int | 否 | 无 | — | 积分，负数表示扣回 |
| `season_id` | int | 是 | NULL | IDX | 赛季 id |
| `biz_date` | date | 否 | 无 | IDX组合 | 业务日期：运动取提交日，签到取签到日 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间（落库时间，可能与 `biz_date` 不同） |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 流水详情、分页游标 |
| `uk_user_biz` | 唯一 | `user_id`, `biz_key` | 业务幂等：一次运动/一天签到/一次调整只入账一次 |
| `idx_user_date_type_points` | 普通（覆盖） | `user_id`, `biz_date`, `points_type`, `points` | 今日积分按类型聚合、日上限回填：过滤+分组+求和全在索引内 |
| `idx_user_sport_date` | 普通 | `user_id`, `user_sport_id`, `biz_date` | 按运动维度统计与日上限回填 |
| `idx_season_type` | 普通 | `season_id`, `points_type` | 赛季汇总 |
| `idx_season_user_points` | 普通（覆盖） | `season_id`, `user_id`, `points` | 榜单重建：分组列与聚合列都在索引内，免回表 |
| `idx_sport_record` | 普通 | `sport_record_id` | 反查某次运动产生的积分（前端单次得分展示） |

**业务约束与枚举**

- 只增不改不删；扣回以负数流水表达，不更新原流水。
- `sport:{recordId}` 为正向入账；`adjust:{recordId}` 为失效扣回；`sign:{date}` 为签到（含连续奖励合并）。
- 同一用户 `biz_key` 唯一；任何写入方都必须容忍 `DuplicateKeyException`。
- 结算为 0 分时不写流水（`rawPoints<=0` 或日上限已满直接返回），因此“已结算 0 分”需由前端推断。
- v3.0 起不再保存 `sport_type`，改用 `user_sport_id`；购物支付不返积分，不存在类型 5。

**典型查询与索引匹配**

- 今日积分：`WHERE user_id = ? AND biz_date = ? GROUP BY points_type` → `idx_user_date_type_points` 覆盖扫描（`Extra: Using index`）。
- 日上限回填：`WHERE user_id = ? AND biz_date = ? AND points_type = 1` → `idx_user_date_type_points` 前三列。
- 单次运动得分：`WHERE user_id = ? AND points_type = 1 AND sport_record_id IN (...)` → `idx_sport_record`。
- 赛季榜单重建：`WHERE season_id = ? GROUP BY user_id` → `idx_season_user_points` 覆盖扫描（无回表、无临时表）。
- 按运动汇总：`WHERE user_id = ? AND user_sport_id = ? AND biz_date BETWEEN ? AND ?` → `idx_user_sport_date`。

#### 5.3.2 sport_sign_record · 签到记录

| 项 | 内容 |
|---|---|
| 表名 | `sport_sign_record` |
| 中文名 | 签到记录（Redis BitMap 的落库审计） |
| 归属服务 | yuedong-points |
| 用途 | 实时签到判断走 Redis BitMap，本表持久化「谁在哪天签了」，作为位图丢失后的重建来源 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | AUTO_INCREMENT | PK | 签到记录 id |
| `user_id` | bigint | 否 | 无 | UK组合 | 用户 id |
| `sign_date` | date | 否 | 无 | UK组合 | 签到日期 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 按 id 取记录 |
| `uk_user_date` | 唯一 | `user_id`, `sign_date` | 一天一条，数据库级防重；同时支撑按用户查某月 |
| `idx_sign_date` | 普通 | `sign_date` | 按月清理任务按日期范围删除，组合索引以 user_id 开头无法服务 |

**业务约束与枚举**

- 签到事实以 Redis BitMap 为准；本表是落库审计与连续天数快照。
- 基础 1 分；连续 7/14/28 天分别奖励 10/20/40 分；写入 `sport_points_record` 时合并为一笔 `points_type=2`。

**典型查询与索引匹配**

- 按用户取某月记录（回填/对账）：`WHERE user_id = ? AND sign_date BETWEEN ? AND ?` → `uk_user_date` 范围扫描。
- 按月清理：`WHERE sign_date < 本月1号` → `idx_sign_date` 单列范围（组合索引以 user_id 开头，服务不了）。

#### 5.3.3 sport_season · 运动赛季

| 项 | 内容 |
|---|---|
| 表名 | `sport_season` |
| 中文名 | 运动赛季 |
| 归属服务 | yuedong-points |
| 用途 | 定义积分与榜单的统计周期；当前赛季取 `status=1` 中 id 最大者 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | int | 否 | AUTO_INCREMENT | PK | 赛季 id |
| `name` | varchar(50) | 否 | 无 | UK | 赛季名称 |
| `begin_date` | date | 否 | 无 | IDX | 开始日期 |
| `end_date` | date | 否 | 无 | IDX | 结束日期 |
| `status` | tinyint | 否 | `0` | — | 状态：0 未开始、1 进行中、2 已结束 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 按 id 取赛季 |
| `uk_name` | 唯一 | `name` | 防重名 |
| `idx_date` | 普通 | `begin_date`, `end_date` | 按当前日期定位进行中赛季 |

**业务约束与枚举**

- 种子赛季：`2026年11月赛季`（2026-11-01 ~ 2026-11-30，status=1）。
- 同时可有多个 `status=1` 的赛季，`SeasonService` 取 id 最大者作为当前赛季。
- 表上不设 `create_time` / `update_time`：赛季周期已由 `begin_date` / `end_date` 表达，创建时间不提供额外信息。

**典型查询与索引匹配**

- 当前赛季：`WHERE status = 1 ORDER BY id DESC LIMIT 1` → 主键反向扫描即可。
- 日期窗口：`WHERE begin_date <= ? AND end_date >= ?` → `idx_date`。

#### 5.3.4 sport_board · 赛季总榜归档

| 项 | 内容 |
|---|---|
| 表名 | `sport_board` |
| 中文名 | 赛季总榜归档（实时榜在 Redis ZSet） |
| 归属服务 | yuedong-points |
| 用途 | 赛季结束后按流水聚合，固化**前 100 名**供历史榜单查询（实时榜仍在 Redis ZSet） |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | AUTO_INCREMENT | PK | 榜单记录 id |
| `season_id` | int | 否 | 无 | UK组合、IDX | 赛季 id |
| `user_id` | bigint | 否 | 无 | UK组合 | 用户 id |
| `points` | int | 否 | `0` | IDX | 赛季总积分 |
| `rank_no` | int | 是 | NULL | IDX | 归档时的名次 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 按 id 取记录 |
| `uk_season_user` | 唯一 | `season_id`, `user_id` | 一人一季一条 |
| `idx_season_points` | 普通 | `season_id`, `points` | 按积分倒序出榜 |
| `idx_season_rank` | 普通 | `season_id`, `rank_no` | 按名次查询 |

**业务约束与枚举**

- 只保存归档快照；实时排名仍以 `yuedong:board:total:{seasonId}` 为准。
- 净积分为 0 的用户在 Redis 重建时不入榜，归档时同样不落行。
- **只存前 100 名**：全量排名可由流水重算，归档只覆盖用户真正会看的头部；`rank_no` 从 1 开始，按「积分倒序、同分按 user_id 升序」。
- 写入方式：先 `DELETE WHERE season_id` 再批量插入，重复归档不叠加。
- 表上不设 `create_time` / `update_time`：归档语义是「写一次、永不修改」，`update_time` 永远等于 `create_time`。

**典型查询与索引匹配**

- 历史榜单页：`WHERE season_id = ? ORDER BY points DESC LIMIT ?,?` → `idx_season_points` 反向扫描。
- 我的名次：`WHERE season_id = ? AND user_id = ?` → `uk_season_user`。

---

### 5.4 yuedong_product（商品/订单库）

#### 5.4.1 product_category · 运动产品分类

| 项 | 内容 |
|---|---|
| 表名 | `product_category` |
| 中文名 | 运动产品分类 |
| 归属服务 | yuedong-product |
| 用途 | 商品分类字典，前台只展示启用分类并按 `sort` 升序 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 分类 id，种子固定值（INPUT） |
| `name` | varchar(50) | 否 | 无 | — | 分类名称 |
| `sort` | int | 否 | `0` | IDX | 排序 |
| `status` | tinyint | 否 | `1` | IDX | 状态：0 停用、1 启用 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间 |
| `update_time` | datetime | 否 | `CURRENT_TIMESTAMP`（更新自动刷新） | — | 更新时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 按 id 取分类 |
| `idx_status_sort` | 普通 | `status`, `sort` | 前台只查启用分类并按 sort 排序 |

**业务约束与枚举**

- 种子分类：1 跑步装备、2 骑行装备、3 健身器材。
- id 手工维护（`IdType.INPUT`），新增必须显式赋值。

**典型查询与索引匹配**

- 分类页：`WHERE status = 1 ORDER BY sort` → `idx_status_sort` 完全匹配。

#### 5.4.2 product · 运动产品

| 项 | 内容 |
|---|---|
| 表名 | `product` |
| 中文名 | 运动产品 |
| 归属服务 | yuedong-product |
| 用途 | 商品主数据，价格以分存储，库存与销量走原子增减 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 商品 id，雪花 ID |
| `category_id` | bigint | 否 | 无 | IDX | 分类 id（逻辑） |
| `name` | varchar(100) | 否 | 无 | — | 商品名称 |
| `price` | int | 否 | 无 | — | 价格，分 |
| `stock` | int | 否 | `0` | — | 库存 |
| `sold` | int | 否 | `0` | — | 已售数量 |
| `cover_url` | varchar(255) | 是 | NULL | — | 封面 |
| `detail` | text | 是 | NULL | — | 商品详情（富文本） |
| `status` | tinyint | 否 | `1` | IDX | 状态：0 下架、1 上架 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | IDX | 创建时间 |
| `update_time` | datetime | 否 | `CURRENT_TIMESTAMP`（更新自动刷新） | — | 更新时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 详情、下单读取 |
| `idx_category_status` | 普通 | `category_id`, `status` | 分类页只查上架商品 |
| `idx_status_create` | 普通 | `status`, `create_time` | 新品/上架列表按时间倒序 |

**业务约束与枚举**

- `stock`、`sold` 只能通过 `ProductMapper#decrStock/#incrStock` 原子 SQL 变更，禁止读改写。
- 前台查询与下单只认 `status=1`。
- 种子商品 id=1001/1002/1003，`smoke-test.sh` 依赖 1001。

**典型查询与索引匹配**

- 分类列表：`WHERE category_id = ? AND status = 1` → `idx_category_status`。
- 新品列表：`WHERE status = 1 ORDER BY create_time DESC` → `idx_status_create`。
- 下单校验：主键读取后判断状态与价格。

#### 5.4.3 coupon · 优惠券模板

| 项 | 内容 |
|---|---|
| 表名 | `coupon` |
| 中文名 | 优惠券模板 |
| 归属服务 | yuedong-product |
| 用途 | 定义优惠规则、发放配额、领取/使用时间窗口与状态 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 优惠券 id，雪花 ID |
| `name` | varchar(50) | 否 | 无 | — | 优惠券名称 |
| `discount_type` | tinyint | 否 | 无 | — | 折扣类型：1 每满减、2 折扣、3 无门槛、4 满减 |
| `discount_value` | int | 否 | 无 | — | 折扣值：满减存金额（分），折扣存折扣率（如 80） |
| `threshold_amount` | int | 否 | `0` | — | 使用门槛，分 |
| `max_discount_amount` | int | 否 | `0` | — | 最高优惠金额，分，0 不限制 |
| `total_num` | int | 否 | `0` | — | 总数量 |
| `issue_num` | int | 否 | `0` | — | 已发放数量 |
| `used_num` | int | 否 | `0` | — | 已使用数量 |
| `user_limit` | int | 否 | `1` | — | 每人限领数量 |
| `issue_begin_time` | datetime | 是 | NULL | IDX | 发放开始时间 |
| `issue_end_time` | datetime | 是 | NULL | — | 发放结束时间 |
| `term_days` | int | 否 | `0` | — | 有效期天数，0 表示使用固定有效期 |
| `term_begin_time` | datetime | 是 | NULL | — | 有效期开始时间 |
| `term_end_time` | datetime | 是 | NULL | — | 有效期结束时间 |
| `status` | tinyint | 否 | `1` | IDX | 状态：1 待发放、2 未开始、3 发放中、4 已结束、5 暂停 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间 |
| `update_time` | datetime | 否 | `CURRENT_TIMESTAMP`（更新自动刷新） | — | 更新时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 领券、试算、后台维护 |
| `idx_status_issue` | 普通 | `status`, `issue_begin_time` | 发放任务扫描「发放中」且已到发放时间的券 |

**业务约束与枚举**

- 当前实现只使用 `status=3`（发放中）与 `status=5`（暂停）；1/2/4 为 DDL 预留。
- `issue_num`、`used_num` 只能通过 Mapper 原子 SQL 增减，防超发、防负数。
- `discount_type=1` 每满减：`(total / threshold) * discount_value`；=2 折扣：`total * (100 - discount_value) / 100`；=3/4 直减 `discount_value`；结果受 `max_discount_amount` 与订单总额双重上限约束。
- 有效期：模板给定 `term_begin_time/term_end_time` 优先；否则领取时间 + `term_days`（<=0 时默认 30 天）。

**典型查询与索引匹配**

- 领券中心：`WHERE status = 3 AND (issue_begin_time IS NULL OR issue_begin_time <= NOW()) AND (issue_end_time IS NULL OR issue_end_time >= NOW())` → `idx_status_issue` 先按状态收窄，时间条件过滤。
- 后台全量：`ORDER BY create_time DESC`，表较小，全表 + 排序可接受。

#### 5.4.4 user_coupon · 用户优惠券

| 项 | 内容 |
|---|---|
| 表名 | `user_coupon` |
| 中文名 | 用户优惠券（券实例） |
| 归属服务 | yuedong-product |
| 用途 | 记录每个用户领取的每一张券及其实例有效期与使用状态 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 用户券 id，雪花 ID |
| `user_id` | bigint | 否 | 无 | IDX | 用户 id |
| `coupon_id` | bigint | 否 | 无 | IDX | 优惠券模板 id（逻辑） |
| `request_id` | varchar(64) | 是 | NULL | UK | 领券请求 id，MQ 消费幂等 |
| `term_begin_time` | datetime | 是 | NULL | — | 有效期开始时间 |
| `term_end_time` | datetime | 是 | NULL | — | 有效期结束时间 |
| `used_time` | datetime | 是 | NULL | — | 使用时间 |
| `status` | tinyint | 否 | `1` | IDX | 状态：1 未使用、2 已使用、3 已过期 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间（领取时间） |
| `update_time` | datetime | 否 | `CURRENT_TIMESTAMP`（更新自动刷新） | — | 更新时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 核销、退还、详情 |
| `uk_request_id` | 唯一 | `request_id` | 领券（含 MQ 重复消费）只发一次 |
| `idx_user_status` | 普通 | `user_id`, `status` | 查「我的可用/已用/过期券」 |
| `idx_coupon_id` | 普通 | `coupon_id` | 统计单张券的领取与核销 |

**业务约束与枚举**

- 状态流转：1 → 2（下单核销）、2 → 1（取消订单退还）；3 由过期任务写入。
- `request_id` 允许 NULL；MySQL 唯一索引允许多个 NULL，因此历史/手工数据不受影响。
- 领券三层并发控制：Redis `SET NX`（券 + 用户，5 秒）→ `issue_num` 条件更新占名额 → `uk_request_id` 兜底。

**典型查询与索引匹配**

- 我的券：`WHERE user_id = ? AND status = ? ORDER BY create_time DESC` → `idx_user_status`。
- 领券限领校验：`WHERE user_id = ? AND coupon_id = ?` → `idx_coupon_id` 回表后按用户过滤（也可由 `idx_user_status` 辅助）。
- 重复领券：插入 `request_id` → `uk_request_id`。

#### 5.4.5 sport_order · 运动产品订单

| 项 | 内容 |
|---|---|
| 表名 | `sport_order` |
| 中文名 | 运动产品订单 |
| 归属服务 | yuedong-product |
| 用途 | 订单主表，保存金额、状态、支付/关闭时间与使用的用户券 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 订单 id，雪花 ID |
| `order_no` | varchar(32) | 否 | 无 | UK | 订单号（`YD` + 毫秒时间戳 + 4 位随机数） |
| `request_id` | varchar(64) | 是 | NULL | UK | 下单请求 id，用于幂等 |
| `user_id` | bigint | 否 | 无 | IDX | 用户 id |
| `total_amount` | int | 否 | 无 | — | 商品总额，分 |
| `discount_amount` | int | 否 | `0` | — | 优惠金额，分 |
| `pay_amount` | int | 否 | 无 | — | 实付金额，分 |
| `coupon_ids` | varchar(255) | 是 | NULL | — | 使用的用户券 id，逗号分隔（当前最多一张） |
| `status` | tinyint | 否 | `0` | IDX | 状态：0 待支付、1 已支付、2 已取消、3 已完成、4 已退款 |
| `pay_time` | datetime | 是 | NULL | — | 支付时间 |
| `close_time` | datetime | 是 | NULL | — | 关闭时间 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | IDX | 创建时间 |
| `update_time` | datetime | 否 | `CURRENT_TIMESTAMP`（更新自动刷新） | — | 更新时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 支付、取消、详情 |
| `uk_order_no` | 唯一 | `order_no` | 对外单号唯一 |
| `uk_request_id` | 唯一 | `request_id` | 重复提交只生成一单 |
| `idx_user_status` | 普通 | `user_id`, `status` | 「我的订单」按状态筛选 |
| `idx_create_time` | 普通 | `create_time` | 超时关单扫描与对账 |

**业务约束与枚举**

- 实现中的状态机只有 `0 → 1`（模拟支付）与 `0 → 2`（用户取消/超时关单）；3/4 为 DDL 预留，当前无写入路径。
- 所有状态更新都带 `eq(status, 0)` 原状态条件，避免并发重复取消/支付覆盖。
- 超时关单：每 5 分钟扫描 `status=0 AND create_time < NOW()-30min`，单次最多 100 条。
- `request_id` 允许 NULL；非空时唯一。

**典型查询与索引匹配**

- 我的订单：`WHERE user_id = ? [AND status = ?] ORDER BY create_time DESC` → 有状态条件时走 `idx_user_status`；无状态条件时可按 `user_id` 过滤后排序，订单量大时建议补 `(user_id, create_time)` 索引。
- 超时扫描：`WHERE status = 0 AND create_time < ? LIMIT 100` → `idx_create_time`。
- 幂等下单：`WHERE user_id = ? AND request_id = ?` → `uk_request_id`（唯一等值），并发插入由唯一索引兜底。

#### 5.4.6 sport_order_item · 运动产品订单明细

| 项 | 内容 |
|---|---|
| 表名 | `sport_order_item` |
| 中文名 | 运动产品订单明细 |
| 归属服务 | yuedong-product |
| 用途 | 保存下单时的商品名称、封面、单价快照与实付分摊，取消时按数量回补库存 |

| 字段 | 类型 | NULL | 默认值 | 键 | 说明 |
|---|---|---|---|---|---|
| `id` | bigint | 否 | 无 | PK | 订单明细 id，雪花 ID |
| `order_id` | bigint | 否 | 无 | IDX | 订单 id |
| `product_id` | bigint | 否 | 无 | IDX | 商品 id |
| `product_name` | varchar(100) | 否 | 无 | — | 商品名称快照 |
| `product_cover` | varchar(255) | 是 | NULL | — | 商品封面快照 |
| `price` | int | 否 | 无 | — | 商品单价，分 |
| `quantity` | int | 否 | `1` | — | 数量 |
| `discount_amount` | int | 否 | `0` | — | 分摊优惠金额，分 |
| `real_amount` | int | 否 | 无 | — | 实付金额，分 |
| `create_time` | datetime | 否 | `CURRENT_TIMESTAMP` | — | 创建时间 |

**索引设计**

| 索引名 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| `PRIMARY` | 主键 | `id` | 按 id 取明细 |
| `idx_order_id` | 普通 | `order_id` | 按订单取全部明细 |
| `idx_product_id` | 普通 | `product_id` | 统计单品销量 |

**业务约束与枚举**

- 快照字段只在下单时写入，之后不随商品变更。
- 取消/超时关单按 `quantity` 逐行回补 `product.stock`。

**典型查询与索引匹配**

- 订单详情：`WHERE order_id = ?` → `idx_order_id`。
- 单品统计：`WHERE product_id = ?` → `idx_product_id`。

---

## 6. PostgreSQL Agent 库设计

> 库名 `yuedong_agent`，依赖扩展 `vector`（pgvector）与 `pg_trgm`。表结构以 `agent/app/memory/models.py` 与 `agent/migrations/versions/*.py` 为准。
>
> 说明：下表的「默认值」列，除 `agent_outbox.status`、`agent_outbox.attempts` 在迁移中设置了 `server_default` 外，其余均为 SQLAlchemy 应用层 `default`，数据库层不设默认值；应用必须显式传值或依赖 ORM。

### 6.1 agent_conversation · 会话

| 项 | 内容 |
|---|---|
| 表名 | `agent_conversation` |
| 中文名 | Agent 会话 |
| 归属 | Agent Memory Service |
| 用途 | 会话元数据、软删除、生成锁（防同一会话并发生成） |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | varchar(32) | 否 | 无 | 主键，`uuid4().hex`（32 位十六进制） |
| `user_id` | bigint | 否 | 无 | 用户 id（逻辑关联 MySQL `yd_user`） |
| `title` | varchar(100) | 否 | `'新对话'` | 会话标题，首条用户消息可自动改写 |
| `status` | varchar(16) | 否 | `'idle'` | `idle` / `generating` |
| `generating_at` | timestamptz | 是 | NULL | 进入 generating 的加锁时间，用于判断陈旧锁 |
| `generation_token` | varchar(32) | 是 | NULL | 生成租约令牌，防止旧请求覆盖新生成 |
| `message_count` | integer | 否 | `0` | 消息总数，同时作为下一个 `seq` 的基数 |
| `last_message_at` | timestamptz | 是 | NULL | 最近消息时间，列表排序与空闲归档依据 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |
| `updated_at` | timestamptz | 否 | `utcnow()` | 更新时间（UTC） |
| `deleted_at` | timestamptz | 是 | NULL | 软删除标记，非空即删除 |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键（PostgreSQL 默认名） | 主键 | `id` | 会话唯一 |
| `idx_conv_user_list` | 普通 | `user_id`, `deleted_at`, `last_message_at` | 列表页按用户 + 未删除 + 最近活跃排序 |
| `idx_conv_status` | 普通 | `status`, `generating_at` | 找回超时的 generating 会话 |

**状态机与语义**

- `idle → generating`：生成开始，写 `generating_at` 与 `generation_token`；`generating → idle`：生成结束或失败释放。
- 租约默认 90 秒（`generation_lease_seconds`），心跳 30 秒（`generation_heartbeat_seconds`）；超过租约视为陈旧锁，允许下一个请求抢占。
- 所有业务查询必须带 `deleted_at IS NULL`；删除会话走软删除 + 归档任务。

**典型查询**

- 会话列表：`WHERE user_id = ? AND deleted_at IS NULL ORDER BY last_message_at DESC` → `idx_conv_user_list`。
- 陈旧锁找回：`WHERE status = 'generating' AND generating_at < NOW() - INTERVAL '90 seconds'` → `idx_conv_status`。

### 6.2 agent_message · 会话消息

| 项 | 内容 |
|---|---|
| 表名 | `agent_message` |
| 中文名 | 会话消息 |
| 归属 | Agent Memory Service |
| 用途 | 保存用户/助手消息正文、工具步骤、token 统计，支持幂等提交与增量上下文 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 消息 id |
| `conversation_id` | varchar(32) | 否 | 无 | 会话 id |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `seq` | integer | 否 | 无 | 会话内序号，从 1 递增 |
| `role` | varchar(16) | 否 | 无 | `user` / `assistant`（工具步骤随主体消息存 `steps_json`） |
| `content` | text | 否 | 无 | 消息正文 |
| `status` | varchar(16) | 否 | `'completed'` | `completed` / `aborted` / `error` |
| `steps_json` | jsonb | 是 | NULL | 工具调用步骤（名称、参数、结果摘要） |
| `model` | varchar(64) | 是 | NULL | 生成模型名 |
| `prompt_tokens` | integer | 是 | NULL | 输入 token 数 |
| `completion_tokens` | integer | 是 | NULL | 输出 token 数 |
| `client_message_id` | varchar(36) | 是 | NULL | 客户端消息 id，用于幂等 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 消息唯一 |
| `uk_conv_seq` | 唯一 | `conversation_id`, `seq` | 同一会话内序号唯一，并发写入由数据库兜底 |
| `uk_conv_client` | 唯一 | `conversation_id`, `client_message_id` | 同一会话内客户端消息 id 唯一，杜绝重复提交 |
| `idx_msg_conv_time` | 普通 | `conversation_id`, `created_at` | 按会话取消息、时间范围查询 |
| `idx_msg_user_time` | 普通 | `user_id`, `created_at` | 跨会话按用户查消息（审计/统计） |

**状态机与语义**

- 写入消息与更新 `agent_conversation.message_count = seq` 在同一事务；`seq = message_count + 1`。
- 中断/失败的助手消息也保留，`status` 标记 `aborted`/`error`，避免上下文断档。
- `client_message_id` 可空；PostgreSQL 唯一约束允许多个 NULL，因此历史消息不冲突。

**典型查询**

- 最近消息：`WHERE conversation_id = ? ORDER BY seq DESC LIMIT ?` → `uk_conv_seq` 反向扫描。
- 摘要后的增量：`WHERE conversation_id = ? AND seq > ? ORDER BY seq` → `uk_conv_seq` 范围扫描。

### 6.3 agent_conversation_summary · 会话摘要

| 项 | 内容 |
|---|---|
| 表名 | `agent_conversation_summary` |
| 中文名 | 会话摘要 |
| 归属 | Agent Memory Service |
| 用途 | 按版本保存压缩摘要，控制长会话上下文预算 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 摘要 id |
| `conversation_id` | varchar(32) | 否 | 无 | 会话 id |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `version` | integer | 否 | 无 | 摘要版本，从 1 递增 |
| `covered_until_seq` | integer | 否 | 无 | 摘要已覆盖到的消息 seq |
| `summary_json` | jsonb | 否 | 无 | 结构化摘要（事实、意图、待办、偏好） |
| `prompt_version` | varchar(32) | 是 | NULL | 摘要提示词版本 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 摘要唯一 |
| `uk_summary_version` | 唯一 | `conversation_id`, `version` | 同一会话版本唯一 |
| `idx_summary_latest` | 普通 | `conversation_id`, `version` | 取最新版本（倒序） |

**语义**

- 助手消息 `seq` 每满 N 条触发一次摘要：`every=max(2, summary_every_messages)`，`should_summarize = (assistant.seq >= every and assistant.seq % every == 0)`，默认 `every=8`。
- 上下文构造：取最新摘要 + `seq > covered_until_seq` 的消息；摘要覆盖范围内不再重复注入正文。
- 旧版本保留用于回滚与对比，不覆盖更新。

**典型查询**

- 最新摘要：`WHERE conversation_id = ? ORDER BY version DESC LIMIT 1` → `idx_summary_latest`。

### 6.4 agent_memory · 长期记忆

| 项 | 内容 |
|---|---|
| 表名 | `agent_memory` |
| 中文名 | 长期记忆 |
| 归属 | Agent Memory Service |
| 用途 | 用户级稳定事实（偏好、限制、目标、画像），支持向量召回、版本、TTL、衰减与软删除 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 记忆 id |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `memory_key` | varchar(64) | 否 | 无 | 模型原始 key，保留用于展示/审计 |
| `canonical_key` | varchar(128) | 是 | NULL | 系统统一身份，如 `profile.name` |
| `canonical_source` | varchar(16) | 是 | NULL | `alias` / `fallback` / `canonical` / `manual` |
| `memory_type` | varchar(32) | 否 | 无 | `preference` / `constraint` / `goal` / `profile` |
| `value` | text | 否 | 无 | 记忆正文（抽取限制不超过 300 字） |
| `confidence` | numeric(3,2) | 否 | `0.80` | 置信度 0.00~1.00 |
| `version` | integer | 否 | `1` | 版本号，每次更新/衰减 +1 |
| `status` | varchar(16) | 否 | `'active'` | `active` / `expired` / `deleted` / `superseded` |
| `source_conversation_id` | varchar(32) | 是 | NULL | 来源会话 |
| `source_message_id` | bigint | 是 | NULL | 来源助手消息 |
| `valid_from` | timestamptz | 否 | `utcnow()` | 生效时间 |
| `expires_at` | timestamptz | 是 | NULL | 过期时间，NULL 表示长期 |
| `last_accessed_at` | timestamptz | 是 | NULL | 最近一次被注入上下文的时间 |
| `access_count` | integer | 否 | `0` | 被召回注入次数 |
| `embedding` | vector(512) | 是 | NULL | bge-small-zh 512 维向量，与知识库同维 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |
| `updated_at` | timestamptz | 否 | `utcnow()` | 更新时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 记忆唯一 |
| `uk_memory_user_key` | 唯一 | `user_id`, `memory_key` | 同一用户原始 key 唯一，兼容旧逻辑 |
| `idx_memory_user_type` | 普通 | `user_id`, `memory_type`, `status` | 按用户 + 类型 + 状态筛选 |
| `idx_memory_canonical` | 普通 | `user_id`, `canonical_key` | 按统一身份查找 |
| `uk_memory_user_canonical_active` | 部分唯一 | `user_id`, `canonical_key`，条件 `status='active' AND canonical_key IS NOT NULL` | 只约束 active 行；允许 superseded/deleted 保留同一 canonical_key 作历史 |
| `idx_memory_value_trgm` | GIN | `value`，`gin_trgm_ops` | forget 时按 value 模糊匹配 |
| `idx_memory_key_trgm` | GIN | `memory_key`，`gin_trgm_ops` | forget 时按 key 模糊匹配 |
| `idx_memory_embedding_hnsw` | HNSW | `embedding`，`m=16`、`ef_construction=64`、`vector_cosine_ops` | 余弦距离语义召回 |

**状态机**

```mermaid
stateDiagram-v2
    [*] --> active: 新增/命中 upsert
    active --> active: 更新(value/confidence/version+1)
    active --> expired: expires_at 到期
    active --> deleted: 用户删除/forget
    active --> superseded: 合并淘汰
    deleted --> active: 同 canonical_key 再次被提到（复活）
    superseded --> active: 同 canonical_key 再次被提到（复活）
```

**关键语义**

- `canonical_key` 才是身份；`memory_key` 只保留首次写入的原始命名。
- 更新时旧值写入 `agent_memory_history`，`version+1`；状态重置为 `active`（支持「忘记后又重新提到」复活）。
- 向量 512 维；召回时 `SET LOCAL hnsw.ef_search = 40`、`hnsw.iterative_scan = relaxed_order`，先取 4 倍候选（12~50）再按 `0.65*语义 + 0.20*新鲜度 + 0.10*置信度 + 0.05*频率` 重排。
- TTL 来自抽取字段 `ttl_days`，合法范围 0~3650；0 表示不过期。

**典型查询**

- 语义召回：`WHERE user_id = ? AND status = 'active' AND embedding IS NOT NULL ORDER BY embedding <=> ? LIMIT 48` → HNSW。
- 列出记忆：`WHERE user_id = ? AND status = 'active' ORDER BY updated_at DESC` → 按 `idx_memory_user_type` 前缀收窄用户，结果集较小，排序在内存完成。
- 按身份更新：`WHERE user_id = ? AND canonical_key = ? AND status = 'active'` → 部分唯一索引。

### 6.5 agent_memory_history · 记忆历史版本

| 项 | 内容 |
|---|---|
| 表名 | `agent_memory_history` |
| 中文名 | 记忆历史版本 |
| 归属 | Agent Memory Service |
| 用途 | 每次更新/衰减/合并前快照旧值，支持追溯与回滚 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 历史 id |
| `memory_id` | bigint | 否 | 无 | 记忆 id |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `version` | integer | 否 | 无 | 被快照的版本号 |
| `value` | text | 否 | 无 | 旧正文 |
| `confidence` | numeric(3,2) | 是 | NULL | 旧置信度 |
| `source_conversation_id` | varchar(32) | 是 | NULL | 旧来源会话 |
| `source_message_id` | bigint | 是 | NULL | 旧来源消息 |
| `created_at` | timestamptz | 否 | `utcnow()` | 快照时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 历史唯一 |
| `uk_memory_version` | 唯一 | `memory_id`, `version` | 同一记忆同一版本只快照一次 |

**语义**

- 只追加不修改；`memory_id + version` 唯一保证重复维护不会写重复历史。
- 衰减到置信度下限（0.30）后不再写历史，避免无意义刷版本。

**典型查询**

- 查看版本历史：`WHERE memory_id = ? ORDER BY version DESC` → `uk_memory_version`。

### 6.6 agent_memory_key_alias · 记忆 key 别名

| 项 | 内容 |
|---|---|
| 表名 | `agent_memory_key_alias` |
| 中文名 | 记忆 key 别名表 |
| 归属 | Agent Memory Service |
| 用途 | 把模型自由写法（含中文）映射到统一 `canonical_key` |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 别名 id |
| `alias` | varchar(64) | 否 | 无 | 别名，统一小写/下划线，允许中文 |
| `canonical_key` | varchar(128) | 否 | 无 | 统一身份，如 `profile.name` |
| `memory_type` | varchar(32) | 是 | NULL | 可选类型约束，NULL 表示不限制 |
| `status` | varchar(16) | 否 | `'active'` | `active` / `disabled` |
| `source` | varchar(32) | 否 | `'seed'` | `seed` / `manual` |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |
| `updated_at` | timestamptz | 否 | `utcnow()` | 更新时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 别名唯一 |
| `uk_memory_alias` | 唯一 | `alias` | 一个别名只映射一个身份 |
| `idx_alias_trgm` | GIN | `alias`，`gin_trgm_ops` | forget 时按别名模糊匹配 |

**语义**

- 归一化规则：小写、标点转下划线、保留中文、压缩连续下划线。
- 迁移内置种子别名，例如 `name/user_name/姓名 → profile.name`、`职业 → profile.occupation`、`膝盖疼 → constraint.knee_injury`、`10k_goal → goal.10k`；后续迁移补齐 `nickname/昵称 → profile.name` 与每周训练次数系列。

**典型查询**

- 精确查别名：`WHERE alias = ? AND status = 'active'` → `uk_memory_alias`。
- 模糊候选：`WHERE alias % ?` → `idx_alias_trgm`。

### 6.7 agent_memory_decision · 记忆抽取审计

| 项 | 内容 |
|---|---|
| 表名 | `agent_memory_decision` |
| 中文名 | 记忆抽取决策审计 |
| 归属 | Agent Memory Service |
| 用途 | 保存模型原始输出、校验结果与匹配策略，便于回溯为何写入/丢弃 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 审计 id |
| `conversation_id` | varchar(32) | 是 | NULL | 会话 id |
| `message_id` | bigint | 是 | NULL | 助手消息 id |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `model` | varchar(64) | 是 | NULL | 抽取使用的模型 |
| `prompt_version` | varchar(32) | 是 | NULL | 提示词版本，如 `memory-v1` |
| `raw_json` | jsonb | 是 | NULL | 模型原始 JSON |
| `action` | varchar(16) | 是 | NULL | `save` / `update` / `skip` / `forget` |
| `scope` | varchar(16) | 是 | NULL | `long_term` 等 |
| `memory_type` | varchar(32) | 是 | NULL | 记忆类型 |
| `memory_key` | varchar(64) | 是 | NULL | 模型给出的原始 key |
| `canonical_key` | varchar(128) | 是 | NULL | 解析后的统一身份 |
| `value` | text | 是 | NULL | 模型给出的正文 |
| `confidence` | numeric(3,2) | 是 | NULL | 模型给出的置信度 |
| `sensitivity` | varchar(16) | 是 | NULL | `normal` / `sensitive` |
| `match_strategy` | varchar(32) | 是 | NULL | `alias` / `fallback` / `key` / `value` / `trgm` / `vector` / `canonical` |
| `candidates_json` | jsonb | 是 | NULL | forget 歧义时的候选列表 |
| `validation_result` | varchar(32) | 是 | NULL | 见下方枚举 |
| `applied_memory_id` | bigint | 是 | NULL | 实际写入/删除的记忆 id |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 审计唯一 |
| `idx_decision_user_time` | 普通 | `user_id`, `created_at` | 按用户回溯抽取历史 |
| `idx_decision_conversation` | 普通 | `conversation_id`, `created_at` | 按会话回溯 |

**`validation_result` 枚举**

`pending`、`applied`、`skipped`、`skipped_scope`、`invalid_action`、`invalid_key`、`invalid_value`、`invalid_type`、`dynamic_data`、`low_confidence`、`forgotten`、`forget_not_found`、`forget_ambiguous`。

**语义**

- 每条模型提议先落审计再校验，拒绝也要留痕。
- 同一助手消息只抽取一次：`WHERE message_id = ? AND user_id = ?` 命中即跳过。
- `match_strategy` 同时记录 canonical 解析来源与 forget 匹配策略。

**典型查询**

- 最近抽取：`WHERE user_id = ? ORDER BY created_at DESC LIMIT ?` → `idx_decision_user_time`。
- 会话审计：`WHERE conversation_id = ? ORDER BY created_at` → `idx_decision_conversation`。

### 6.8 agent_job · 后台任务

| 项 | 内容 |
|---|---|
| 表名 | `agent_job` |
| 中文名 | Agent 后台任务 |
| 归属 | Agent Memory Service |
| 用途 | 进程内任务队列：摘要、记忆抽取、维护、合并、会话归档 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 任务 id |
| `type` | varchar(32) | 否 | 无 | `summary` / `memory_extract` / `memory_maintenance` / `memory_consolidate` / `archive_conversation` |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `conversation_id` | varchar(32) | 是 | NULL | 关联会话，维护类任务可为空 |
| `status` | varchar(16) | 否 | `'pending'` | `pending` / `running` / `completed` / `failed` |
| `attempts` | integer | 否 | `0` | 已尝试次数 |
| `next_retry_at` | timestamptz | 否 | `utcnow()` | 下次可执行时间（退避） |
| `payload_json` | jsonb | 是 | NULL | 任务参数，如 `purge_after_archive` |
| `last_error` | text | 是 | NULL | 最近错误摘要 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |
| `updated_at` | timestamptz | 否 | `utcnow()` | 更新时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 任务唯一 |
| `idx_job_poll` | 普通 | `status`, `next_retry_at` | worker 只取到期待执行任务 |

**语义**

- `pending → running → completed / failed`；失败按 `min(300, 30*attempts)` 秒退避重排回 `pending`，`attempts >= 3` 置 `failed`。
- 任务领取使用 `FOR UPDATE SKIP LOCKED` 语义（与 outbox 相同的并发安全策略）。
- 维护任务默认每小时执行，合并任务每 6 小时执行一次。

**典型查询**

- 轮询任务：`WHERE status = 'pending' AND next_retry_at <= NOW() ORDER BY id LIMIT ? FOR UPDATE SKIP LOCKED` → `idx_job_poll`。
- 会话在途归档判断：`WHERE type='archive_conversation' AND conversation_id=? AND status IN ('pending','running')` → `idx_job_poll` + 过滤。

### 6.9 agent_outbox · 事务性 Outbox

| 项 | 内容 |
|---|---|
| 表名 | `agent_outbox` |
| 中文名 | 事务性事件出口 |
| 归属 | Agent Memory Service |
| 用途 | 助手消息完成事件与业务写入同事务入队，publisher 轮询发布到 RabbitMQ |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 事件 id，字符串化后作为 `eventId` |
| `event_type` | varchar(64) | 否 | 无 | 事件类型，如 `conversation.completed` |
| `aggregate_id` | varchar(64) | 是 | NULL | 聚合根 id（会话 id） |
| `payload_json` | jsonb | 否 | 无 | 事件载荷 |
| `status` | varchar(16) | 否 | `'pending'`（server_default） | `pending` / `published` / `failed` |
| `attempts` | integer | 否 | `0`（server_default） | 发布尝试次数 |
| `next_retry_at` | timestamptz | 否 | `utcnow()` | 下次可发布时间 |
| `last_error` | text | 是 | NULL | 最近错误（截断 1000 字符） |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |
| `published_at` | timestamptz | 是 | NULL | 发布成功时间 |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 事件唯一 |
| `idx_outbox_poll` | 普通 | `status`, `next_retry_at` | 按状态 + 到期时间取待发布事件 |

**语义**

- 入队与业务写入同事务，只 `flush` 不 `commit`，由调用方提交。
- 发布失败按 30/60/90 秒退避，`attempts >= 3`（`outbox_max_attempts`）后置 `failed`。
- 多 publisher 用 `FOR UPDATE SKIP LOCKED` 锁行，避免重复取同一批。
- 发布成功后 `status='published'`、写 `published_at`、清空 `last_error`。

**典型查询**

- 取待发布：`WHERE status='pending' AND next_retry_at <= NOW() ORDER BY id LIMIT 20 FOR UPDATE SKIP LOCKED` → `idx_outbox_poll`。

### 6.10 agent_event_consumed · 消费幂等

| 项 | 内容 |
|---|---|
| 表名 | `agent_event_consumed` |
| 中文名 | 事件消费幂等表 |
| 归属 | Agent Memory Service |
| 用途 | 同一 `event_id` 只处理一次，替代独立去重缓存 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `event_id` | varchar(64) | 否 | 无 | 事件 id，主键 |
| `event_type` | varchar(64) | 否 | 无 | 事件类型 |
| `consumed_at` | timestamptz | 否 | `utcnow()` | 消费时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `event_id` | 事件级幂等 |

**语义**

- 消费前在独立事务中执行 `pg_advisory_xact_lock(hashtext(event_id))`，再查本表；已存在直接返回。
- 业务处理使用独立 session，避免抽取/摘要内部 `commit` 提前释放锁事务。
- 未知事件类型也标记已消费，避免无限重试。

**典型查询**

- 是否已消费：`WHERE event_id = ?` → 主键等值。

### 6.11 agent_archive · 会话归档清单

| 项 | 内容 |
|---|---|
| 表名 | `agent_archive` |
| 中文名 | 会话归档清单 |
| 归属 | Agent Memory Service |
| 用途 | 每次快照一行，记录对象 key、范围、大小、校验和与保留期 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 归档 id |
| `conversation_id` | varchar(32) | 否 | 无 | 会话 id |
| `user_id` | bigint | 否 | 无 | 用户 id |
| `snapshot_version` | integer | 否 | 无 | 快照版本，从 1 递增 |
| `object_key` | varchar(512) | 否 | 无 | 正文对象 key |
| `manifest_key` | varchar(512) | 是 | NULL | 清单对象 key |
| `format` | varchar(16) | 否 | `'jsonl.gz'` | 归档格式 |
| `schema_version` | integer | 否 | `1` | 归档 schema 版本 |
| `message_from_seq` | integer | 是 | NULL | 起始消息 seq |
| `message_to_seq` | integer | 是 | NULL | 结束消息 seq |
| `message_count` | integer | 否 | `0` | 消息条数 |
| `size_bytes` | bigint | 是 | NULL | 压缩后字节数 |
| `checksum_sha256` | varchar(64) | 是 | NULL | 压缩包 SHA-256 |
| `status` | varchar(16) | 否 | `'ready'` | `ready` / `deleted` |
| `archived_at` | timestamptz | 否 | `utcnow()` | 归档时间（UTC） |
| `expires_at` | timestamptz | 是 | NULL | 保留到期时间 |
| `error_message` | text | 是 | NULL | 失败原因 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 归档唯一 |
| `uk_archive_snapshot` | 唯一 | `conversation_id`, `snapshot_version` | 同一会话同一快照版本只一行 |
| `idx_archive_user_time` | 普通 | `user_id`, `archived_at` | 按用户查归档历史 |
| `idx_archive_expire` | 普通 | `status`, `expires_at` | 过期清理扫描 |

**语义**

- 已有 `ready` 且 `message_to_seq >= conversation.message_count` 的快照直接复用，不重复生成。
- 新版本 `snapshot_version = latest + 1`；对象 key 形如 `tenant=0/user={userId}/conversation={conversationId}/v{version}/messages.jsonl.gz`。
- `expires_at = archived_at + archive_retention_days`（默认 365 天）。
- 过期清理：删除对象与 manifest，状态置 `deleted`；存储异常不改状态，下轮重试。

**典型查询**

- 最新快照：`WHERE conversation_id = ? ORDER BY snapshot_version DESC LIMIT 1` → `uk_archive_snapshot`。
- 过期扫描：`WHERE status='ready' AND expires_at <= NOW()` → `idx_archive_expire`。
- 用户归档：`WHERE user_id = ? ORDER BY archived_at DESC` → `idx_archive_user_time`。

### 6.12 knowledge_chunk · 知识库切块

| 项 | 内容 |
|---|---|
| 表名 | `knowledge_chunk` |
| 中文名 | 知识库切块 |
| 归属 | Agent 知识检索 |
| 用途 | 存放文档切块与 512 维向量，供 RAG 检索；启动时按需重建 |

| 字段 | 类型 | NULL | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | bigint | 否 | BIGSERIAL | 切块 id |
| `source` | varchar(255) | 否 | 无 | 来源文件/文档标识 |
| `chunk_index` | integer | 否 | 无 | 同一来源内的切块序号 |
| `content` | text | 否 | 无 | 切块正文 |
| `embedding` | vector(512) | 否 | 无 | bge-small-zh 512 维向量 |
| `created_at` | timestamptz | 否 | `utcnow()` | 创建时间（UTC） |

**约束与索引**

| 名称 | 类型 | 字段 | 设计目的 |
|---|---|---|---|
| 主键 | 主键 | `id` | 切块唯一 |
| `uk_knowledge_source_chunk` | 唯一 | `source`, `chunk_index` | 同一来源同一切块只入库一次，支持幂等重建 |
| `idx_knowledge_embedding_hnsw` | HNSW | `embedding`，`m=16`、`ef_construction=64`、`vector_cosine_ops` | 与记忆表一致的余弦向量检索 |

**语义**

- 向量维度必须与 `agent_memory.embedding` 一致（512），否则无法共用模型与检索参数。
- 启动预热由 `knowledge_ingest_on_startup` 控制；关闭后仅依赖已有数据检索。

**典型查询**

- 语义检索：`ORDER BY embedding <=> ? LIMIT ?` → HNSW。
- 幂等入库：`(source, chunk_index)` 插入/更新 → 唯一约束。

---

## 7. 关键设计说明

### 7.1 幂等唯一键设计

| 唯一键 | 所在表 | 字段 | 保护的业务动作 | 触发路径 |
|---|---|---|---|---|
| `uk_user_name` | `user_sport` | `user_id`, `name` | 同一用户重复创建同名运动 | 新增“我的运动” |
| `uk_user_biz` | `sport_points_record` | `user_id`, `biz_key` | 同一业务事件重复入账 | MQ 至少一次投递、重试、补投 |
| `uk_user_date` | `sport_sign_record` | `user_id`, `sign_date` | 同一天重复签到 | 签到落库 |
| `uk_request_id` | `sport_order` | `request_id` | 下单接口重复提交 | 前端重试、网关重放 |
| `uk_order_no` | `sport_order` | `order_no` | 订单号碰撞 | 同毫秒随机数冲突 |
| `uk_request_id` | `user_coupon` | `request_id` | 领券重复落库 | MQ 重投、用户连点 |
| `uk_conv_client` | `agent_message` | `conversation_id`, `client_message_id` | Agent 消息重复提交 | 前端重试、断线重连 |
| `uk_conv_seq` | `agent_message` | `conversation_id`, `seq` | 并发写入 seq 冲突 | 同会话并发请求 |
| `uk_memory_user_key` | `agent_memory` | `user_id`, `memory_key` | 同一原始 key 重复 | 旧逻辑/脚本写入 |
| `uk_memory_user_canonical_active` | `agent_memory` | `user_id`, `canonical_key`（仅 active） | 同一事实不同说法并发写入 | 记忆抽取并发 |
| `uk_memory_version` | `agent_memory_history` | `memory_id`, `version` | 同一版本重复快照 | 衰减/合并重试 |

设计要点：

1. **唯一键是最后一道防线，不是唯一手段**。写入前先做业务预检（查 `biz_key`、`request_id`），并发冲突时捕获 `DuplicateKeyException` 并视为成功/已处理。
2. **允许 NULL 的唯一键**：MySQL 与 PostgreSQL 都允许多个 NULL 并存（`request_id`、`client_message_id`），因此历史数据与手工数据不受影响；一旦非空即强约束。
3. **业务键必须稳定**：`biz_key` 使用业务 id 或日期，不用随机数（`adjust:{recordId}` 而非每次生成 UUID），否则重试会绕过幂等。
4. **部分唯一索引**：`agent_memory` 只约束 `active` 行，允许同一 `canonical_key` 的历史版本（`superseded`/`deleted`）保留，兼顾唯一性与可追溯。
5. **运动记录不设幂等号**：同一用户可连续提交多条相同运动，积分以记录 id 区分；`sport:{recordId}` 保证一条记录只入账一次。

### 7.2 积分账本与 Redis 日上限 / 签到 BitMap / 赛季 ZSet 的关系

**数据流总览**

```mermaid
flowchart LR
    A[运动服务<br/>sport_record] -->|sport.record.created<br/>recordId/durationSec| B[积分服务<br/>PointsMqListener]
    B --> C[PointsService.handleCreated]
    C --> D[按时长算分<br/>floor(durationSec/600)×1]
    D --> E[Redis Lua add_points.lua<br/>仅日总上限]
    E --> F[(MySQL<br/>sport_points_record 账本)]
    F --> G[Redis ZSet<br/>yuedong:board:total:seasonId]
    H[SignService] --> I[Redis BitMap<br/>yuedong:sign:userId:yyyyMM]
    I --> J[(MySQL<br/>sport_sign_record 审计)]
    H --> F
    G -->|赛季结束/归档| K[(MySQL<br/>sport_board)]
    L[删除运动记录] -->|sport.record.invalidated| B
```

**角色分工**

| 组件 | 角色 | 是否可重建 |
|---|---|---|
| `sport_points_record` | 唯一账本，所有积分增减的最终事实 | 不可重建（事实源） |
| Redis 日计数 `points:daily:total:*` | 日上限加速器，Lua 原子裁剪 | 可由当日正积分流水回填 |
| Redis 签到 BitMap `sign:*` | 签到事实与连续天数计算 | 不可完全重建（当日事实源） |
| Redis 赛季 ZSet `board:total:*` | 实时榜单 | 可由流水全量重建 |
| `sport_board` | 赛季结束归档快照 | 可由 ZSet/流水重建 |

**运动计分流程（`handleCreated`）**

1. 幂等预检：按 `(user_id, biz_key='sport:{recordId}')` 查账本，已存在直接返回。
2. 按时长算分：`rawPoints = floor(durationSec / 600) × pointsPer10Min`，`pointsPer10Min` 默认 1；不足 10 分钟的部分舍去，`rawPoints<=0` 直接返回（不写流水）。
3. `bizDate` 取事件中的提交日，保证补投/延迟消息仍计入正确日期。
4. 取当前赛季 `season_id`。
5. 日计数 key 不存在时，用当日运动正向流水回填（`setIfAbsent`，TTL 2 天），避免 Redis 过期后额度被重复使用。
6. 执行 `add_points.lua`（只校验全局日上限）：
   - `real = min(rawPoints, dailyCap - totalCurrent)`；
   - 上限已满返回 0；
   - `real <= 0` 返回 0；
   - 否则 `INCRBY` 并 `EXPIRE 172800`。
7. 实际积分 `realPoints > 0` 才落账本（`points_type=1`、`sport_record_id`、`user_sport_id`、`season_id`、`biz_date`）。
8. 账本提交后 `ZINCRBY board:total:{seasonId} realPoints`。

**每日上限**

- 仅保留一个全局运动日上限：配置 `yuedong.points.sport.daily-cap`，默认 100。
- 不再按运动类型分别限额，已删除 `yuedong:points:daily:type:*`。
- 并发安全：上限判断与累加在 Lua 单线程内完成，不会超发。
- 一致性取舍：Redis 与 MySQL 不同事务；Redis 已扣额度但落库失败时「少发」，不会「多发」。

**运动失效扣回（`handleInvalidated`）**

1. 找原正向流水 `biz_key='sport:{recordId}'`，不存在或积分 <= 0 直接返回。
2. 幂等检查 `biz_key='adjust:{recordId}'`。
3. 插入负数调整流水（`points_type=4`），`biz_date` 沿用原流水日期，使今日积分正负相抵。
4. `ZINCRBY` 负数回退赛季榜。

**签到与 BitMap**

- key：`yuedong:sign:{userId}:{yyyyMM}`，第 n 天占第 n-1 位（低位为月初）。
- 防重：`SETBIT key offset 1` 返回旧值；旧值为 1 表示当天已签到，直接抛 `SIGN_DUPLICATE`。
- 连续天数：`BITFIELD GET unsigned(dayOfMonth)` 读取本月已过天数，从低位起数连续 1。
- 奖励：连续 7/14/28 天分别 +10/+20/+40；基础 1 分；合计写入账本 `biz_key='sign:{date}'`、`points_type=2`。
- 落库：`sport_sign_record` 只写 `user_id + sign_date`（连续天数可重算，积分以流水为准），`uk_user_date` 兜底。
- 取舍：Redis 位已置但后续失败时，当天不能再次签到（宁可少发，不可重复发）。

**赛季 ZSet 与重建**

- key：`yuedong:board:total:{seasonId}`，member=userId，score=赛季累计积分。
- 每次账本落库后增量 `ZINCRBY`；扣回为负数。
- 每日 03:00 全量重建：`SET NX yuedong:lock:board:rebuild`（5 分钟）→ 按 `season_id` 汇总账本 → 写临时 key `...:rebuild` → 删除正式 key → `RENAME` 切换。
- 重建期间增量可能丢失，依赖次日重建或积分重算修正；榜单分值必须能由流水求和复原。
- 赛季结束时把 ZSet 固化到 `sport_board`（`uk_season_user` 一人一条）。

**积分类型汇总**

| `points_type` | 含义 | 是否产生 | 备注 |
|---|---|---|---|
| 1 | 运动积分 | 是 | 按时长计算，受单日 100 分上限 |
| 2 | 签到积分 | 是 | 基础 1 分与连续奖励合并为一笔 |
| 3 | 连续签到奖励 | 否（预留） | 当前实现合并进类型 2 |
| 4 | 调整 | 是 | 删除运动记录时写负数扣回 |
| — | 购物积分 | 否 | 购物不返积分，不产生流水 |

### 7.3 订单状态机与库存 / 券核销

```mermaid
stateDiagram-v2
    [*] --> 待支付0: 下单（扣库存、核销券）
    待支付0 --> 已支付1: pay（模拟支付）
    待支付0 --> 已取消2: 用户取消 / 超时30分钟关单
    已支付1 --> 已完成3: 预留（当前未实现）
    已支付1 --> 已退款4: 预留（当前未实现）
    已取消2 --> [*]
    已完成3 --> [*]
    已退款4 --> [*]
```

**字段与动作对应**

| 阶段 | `sport_order` | `sport_order_item` | `product` | `user_coupon` | `coupon` |
|---|---|---|---|---|---|
| 下单 | `status=0`、`order_no`、`request_id`、`total/discount/pay_amount`、`coupon_ids` | 写快照 `product_name/product_cover/price/quantity/discount_amount/real_amount` | `stock -= quantity`（原子，失败即库存不足） | `status 1→2`、`used_time=now` | `used_num += 1` |
| 支付 | `status 0→1`、`pay_time=now` | 不变 | 不变 | 不变 | 不变 |
| 取消/超时 | `status 0→2`、`close_time=now`（带 `eq(status,0)`） | 按行读取 | `stock += quantity` | `status 2→1`、`used_time=NULL` | `used_num -= 1` |

**关键约束**

- 下单幂等：先按 `(user_id, request_id)` 查重，命中直接返回原订单；并发由 `uk_request_id` 兜底。
- 库存：`decrStock` / `incrStock` 原子 SQL；禁止 `updateById` 覆盖库存。
- 券核销：只有本人、`status=1`、在有效期内、金额达门槛才可用；`calculateDiscount` 结果再受 `max_discount_amount` 与订单总额限制。
- 状态更新必须带原状态条件，避免支付与取消并发互相覆盖。
- 超时关单：`status=0 AND create_time < NOW()-30min`，每 5 分钟执行，单批最多 100 条；单笔失败只记日志。
- 已知并发缺口：`cancelInternal` 未校验更新行数，极端并发下可能重复回补库存（见第 11 章）。

### 7.4 记忆的 canonical_key 与 memory_key、状态机、TTL / 衰减 / 合并

**两个 key 的区别**

| 概念 | 字段 | 来源 | 作用 |
|---|---|---|---|
| 原始 key | `memory_key` | 模型自由命名（小写蛇形，2~64 位） | 展示、审计、合并时按 `_` 分词 |
| 统一身份 | `canonical_key` | 别名表 / 类型前缀回退 | 唯一约束、update、forget 的真正依据 |

**canonical_key 解析优先级**（`resolve_canonical_key`）

1. 模型直接给出带类型前缀的 key（如 `profile.name`）→ 原样小写，`canonical_source='canonical'`。
2. 命中 `agent_memory_key_alias.alias`（归一化后）→ 使用映射值，`source='alias'`。
3. 未命中 → `"{memory_type}.{normalize_key_ascii(raw_key)}"`，`source='fallback'`；ASCII 化非法字符转下划线，数字开头补 `k_`，截断 100 字符。

**写入校验顺序**（任一失败即写审计但不落记忆）：

`action` 白名单 → `scope=long_term` → forget 分支 → key 格式 → value 非空且 ≤300 字 → 动态数据过滤（积分/排名/库存/余额/订单号/token/密码/身份证/银行卡）→ 类型白名单 → 置信度 ≥0.6。

**状态机**

```mermaid
stateDiagram-v2
    [*] --> active: 新增
    active --> active: upsert（version+1，历史入 history）
    active --> expired: expires_at 到期（维护任务）
    active --> deleted: 用户删除 / forget
    active --> superseded: 合并淘汰（consolidation）
    deleted --> active: 同 canonical_key 再次写入（复活）
    superseded --> active: 同 canonical_key 再次写入（复活）
```

**TTL**

- 抽取输出 `ttl_days`，合法 0~3650；0 表示长期有效，`expires_at=NULL`。
- 维护任务把 `status='active' AND expires_at <= now` 批量置 `expired`。

**衰减**

- 条件：`active` 且 90 天未访问（或从未访问且创建超 90 天）且本周期（30 天）内未更新。
- 动作：置信度 `×0.9`，下限 `0.30`；写历史、`version+1`、更新 `updated_at`。
- 已到下限不再写历史，避免无意义刷版本。

**合并（consolidation）**

- 每 6 小时执行；同 `memory_type`、`memory_key` 有公共词元、余弦相似度 ≥ `0.94` 才合并。
- 胜者：置信度高者；相同则 `updated_at` 更晚者。
- 两条都先写历史；败者置 `superseded` 且 `version+1`；胜者置信度取两者较高值并 `version+1`。

**forget**

- 候选召回：key/value 精确、trgm 模糊（阈值 0.25）、向量召回；最高分 ≥0.90 自动删除，否则返回候选供确认。
- 删除为软删除（`status='deleted'`），不物理删除，保留历史。

**召回与重排**

- HNSW 取候选（`ef_search=40`，候选 12~50），按 `0.65*语义 + 0.20*新鲜度 + 0.10*置信度 + 0.05*频率` 排序，取 top_k（默认 5）。
- 只有真正注入上下文的记忆才更新 `last_accessed_at` 与 `access_count`；抽取/forget 的候选召回不更新。

### 7.5 归档快照与正文清理

**归档文件格式**

- gzip 压缩的 JSONL：第一行 header，其后每行一条消息。
- header：`schema_version`、`conversation_id`、`user_id`、`title`、`exported_at`。
- 消息行：`id`、`seq`、`role`、`content`、`status`、`steps`、`model`、`prompt_tokens`、`completion_tokens`、`created_at`。
- `gzip.compress(raw, mtime=0)` 保证同内容字节一致，`checksum_sha256` 可作为内容指纹。
- 对象 key：`tenant=0/user={userId}/conversation={conversationId}/v{version}/messages.jsonl.gz`；manifest 同目录 `manifest.json`。

**manifest 字段**

`schema_version`、`conversation_id`、`user_id`、`title`、`snapshot_version`、`message_count`、`message_from_seq`、`message_to_seq`、`size_bytes`、`checksum_sha256`、`archived_at`。

**归档触发**

| 触发 | 说明 | 是否清理正文 |
|---|---|---|
| 删除会话 `DELETE /agent/conversations/{id}` | 归档任务 payload `purge_after_archive=true` | 是 |
| 手动归档 | 只归档 | 否 |
| 空闲归档 | `last_message_at` 超过 `archive_idle_days`（默认 7 天）且无 ready 快照/在途任务 | 否 |

**保留与清理**

- `expires_at = archived_at + 365 天`；维护任务删除对象与 manifest，`status` 置 `deleted`。
- 单条删除失败只记日志，下一轮重试；对象不存在视为成功（删除幂等）。

**正文清理范围**（仅在归档成功后执行，同一事务）

1. `agent_memory_decision`：该会话的抽取审计
2. `agent_conversation_summary`：该会话的摘要版本
3. `agent_message`：该会话的消息
4. `agent_job`：该会话的任务（含当前归档任务，worker 后续标记完成为空更新）
5. `agent_conversation`：会话主记录

**明确保留**

- `agent_archive`：归档元数据与对象存储文件。
- `agent_memory` / `agent_memory_history`：用户级长期记忆，不随单段会话删除。

---

### 7.6 单次运动积分查询与前端展示

**数据基础**：`sport_points_record` 已保存 `sport_record_id`、`user_sport_id` 与实际入账 `points`，无需新增字段即可定位“哪一次运动得了多少分”。运动记录表不冗余积分，保持单一事实源。

**查询接口**

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/points/records/sport-points?recordIds=1,2,3` | 按当前登录用户批量查询单次运动实际积分，返回 `[{recordId, points}]`，仅取 `points_type=1`，单次最多 200 个 id |

**前端展示口径**（运动记录页按当前页记录 id 批量请求一次）：

| 场景 | 展示 |
|---|---|
| 已查到正向流水 | 实际积分（已含日上限裁剪） |
| 时长 < 600 秒 | `0` |
| 当日记录未入账且当日运动积分已达上限 | `0（今日上限）` |
| 当日记录未入账且额度未满 | `计算中`（MQ 尚未消费，刷新即同步） |
| 历史记录未入账 | `0`（当日触达上限后结算为 0 分） |

**说明与取舍**

- 0 分不写流水，因此无法从账本直接区分“未结算”和“结算为 0”；先由前端结合时长与当日额度推断，避免引入结算状态字段。
- 删除记录后该记录不再展示，扣回体现在 `points_type=4` 的负数调整流水中。
- 购物支付不返积分，因此不存在“订单积分”展示。

## 8. Redis Key 设计附录

Redis 用于计数、榜单、签到、分类缓存、分类商品列表缓存、锁与限流，所有 key 以 `yuedong:` 为前缀。

| # | Key 模式 | 类型 | TTL | 写入方 | 读取方 | 用途 |
|---|---|---|---|---|---|---|
| 1 | `yuedong:board:total:{seasonId}` | ZSet | 无 | yuedong-points（`BoardService.increment`、重建任务） | yuedong-points（榜单分页、我的排名） | 赛季实时总榜，member=userId，score=赛季累计积分 |
| 2 | `yuedong:points:daily:total:{yyyy-MM-dd}:{userId}` | String | 2 天（Lua `EXPIRE 172800`） | yuedong-points（Lua / 回填） | yuedong-points | 当日运动积分合计，用于 100 分日上限 |
| 3 | `yuedong:sign:{userId}:{yyyyMM}` | BitMap | 未显式设置（按月分 key，便于按保留策略清理） | yuedong-points（`SignService.sign`） | yuedong-points（签到日历、连续天数） | 月签到，第 n 天占第 n-1 位 |
| 4 | `yuedong:lock:board:rebuild` | String | 5 分钟 | yuedong-points（每日 03:00 重建任务） | 同左 | 榜单重建分布式锁，`SET NX` + finally 删除 |
| 5 | `yuedong:lock:coupon:receive:{couponId}:{userId}` | String | 5 秒 | yuedong-product（`CouponService.receive`） | 同左 | 领券短锁，挡同一用户连点；事务提交后释放 |
| 6 | `yuedong:rate:login:{ip}` | String | 60 秒 | yuedong-gateway（`RateLimitFilter`） | yuedong-gateway | 登录接口固定窗口限流 5 次/分钟 |
| 7 | `yuedong:rate:api:{ip}` | String | 60 秒 | yuedong-gateway | yuedong-gateway | 通用接口固定窗口限流 120 次/分钟 |
| 8 | `yuedong:product:categories:enabled` | String | 30 分钟 | yuedong-product（`ProductService.categories`） | 同左 | 启用商品分类列表 JSON；命中直接返回，未命中回源 MySQL 并回填 |
| 9 | `yuedong:product:category:{categoryId}` | String | 逻辑 45～75 秒 / 物理 5 分钟 | yuedong-product（`ProductListCacheService`） | 同左 | 分类全量上架商品 JSON；逻辑过期返回旧值并异步重建，前台内存分页 |
| 10 | `yuedong:lock:product:category:{categoryId}` | Redisson RLock | 看门狗自动续期 | yuedong-product（异步重建线程） | 同左 | 多 JVM 分类商品缓存重建互斥锁，未获取到锁直接结束重建 |
| 辅助 | `yuedong:board:total:{seasonId}:rebuild` | ZSet | 重建结束即删除/重命名 | yuedong-points 重建任务 | 同左 | 重建临时榜，避免读到半成品 |

补充说明：

- 常量定义在 `yuedong-points/.../constants/RedisKeys.java`：`PREFIX`、`BOARD_TOTAL`、`DAILY_TOTAL`、`SIGN`。
- v3.0 已删除 `yuedong:points:daily:type:*`（单运动类型日上限），升级脚本会清理 `yuedong:points:daily:*` 与 `yuedong:board:total:*`，榜单由 `BoardService` 重建。
- 日计数 key 由 `add_points.lua` 原子读改写，TTL 在脚本内统一设置。
- 限流 key 首次 `INCR` 为 1 时设置 60 秒过期，后续计数不刷新过期时间，形成固定窗口。
- Redis 异常时限流采用 fail-open（放行），避免限流组件故障拖垮网关。
- 分类缓存使用 String JSON，Redis 读取、写入或解析失败时回源 MySQL；当前没有分类写接口，`ProductService.evictCategoryCache()` 预留给后续分类写路径，TTL 是现阶段自动兜底。
- 分类商品列表缓存保存分类全量上架商品，前台在 Java 内存分页；逻辑过期后返回旧值并异步重建，Redisson `RLock` 保证多 JVM 下只有一个重建任务。
- 商品新增、编辑、上下架、换分类及订单库存变化通过 `CacheEvictionSupport` 在事务提交后删除对应分类缓存；MySQL 仍是价格与库存的权威数据源。

---

## 9. RabbitMQ 拓扑附录

### 9.1 运动积分事件（yuedong-sport → yuedong-points）

```text
yuedong.sport.topic (Topic, durable)
  ├─ routingKey: sport.record.created
  │     └─> yuedong.points.sport.created.queue (durable)
  │           └─ 消费失败/重试耗尽 → yuedong.dlx.topic
  │                 └─ routingKey: yuedong.points.sport.created.dlq
  │                       └─> yuedong.points.sport.created.dlq
  └─ routingKey: sport.record.invalidated
        └─> yuedong.points.sport.invalidated.queue (durable)
              └─ 消费失败/重试耗尽 → yuedong.dlx.topic
                    └─ routingKey: yuedong.points.sport.invalidated.dlq
                          └─> yuedong.points.sport.invalidated.dlq
```

| 对象 | 类型 | 名称 | 说明 |
|---|---|---|---|
| 主交换机 | Topic | `yuedong.sport.topic` | 持久化、非自动删除 |
| 死信交换机 | Topic | `yuedong.dlx.topic` | 持久化、非自动删除 |
| 队列 | Queue | `yuedong.points.sport.created.queue` | 计分事件，绑定 DLX，死信路由键 `yuedong.points.sport.created.dlq` |
| 队列 | Queue | `yuedong.points.sport.invalidated.queue` | 扣回事件，绑定 DLX，死信路由键 `yuedong.points.sport.invalidated.dlq` |
| 死信队列 | Queue | `yuedong.points.sport.created.dlq` | 计分死信，仅人工排查/补偿 |
| 死信队列 | Queue | `yuedong.points.sport.invalidated.dlq` | 扣回死信，仅人工排查/补偿 |
| 绑定 | Binding | `sport.record.created` → created queue | 主交换机 |
| 绑定 | Binding | `sport.record.invalidated` → invalidated queue | 主交换机 |
| 绑定 | Binding | `yuedong.points.sport.created.dlq` → created DLQ | 死信交换机 |
| 绑定 | Binding | `yuedong.points.sport.invalidated.dlq` → invalidated DLQ | 死信交换机 |

**消息体（JSON）**

`sport.record.created`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `eventId` | string | 事件唯一标识 |
| `recordId` | long | 运动记录 id，消费端幂等键 `sport:{recordId}` |
| `userId` | long | 用户 id |
| `userSportId` | long | 用户运动 id，写入流水用于按运动汇总 |
| `durationSec` | int | 运动时长（秒），消费端按 `floor(durationSec/600)` 算分 |
| `bizDate` | date | 业务日期（提交日） |
| `occurredAt` | datetime | 事件产生时间 |

> v3.0 起事件不再携带 `sportType`、`rawPoints`、`dailyCap`：积分规则统一固化在积分服务，避免规则变更影响历史消息。

`sport.record.invalidated`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `eventId` | string | 事件唯一标识 |
| `recordId` | long | 被删除的运动记录 id |
| `userId` | long | 用户 id |
| `bizDate` | date | 原业务日期 |
| `reason` | string | 删除/失效原因 |
| `occurredAt` | datetime | 事件产生时间 |

**可靠性**

- 生产者使用 `Jackson2JsonMessageConverter`；发送绑定到事务 `afterCommit`，数据库提交后才投递。
- 发送异常只记录日志、不阻断主流程（极端情况下可能丢事件，当前无补偿任务）。
- 消费者重试次数由 `spring.rabbitmq.listener.simple.retry` 控制，`default-requeue-rejected=false` 保证耗尽后进入 DLQ，而不是无限重回队列。

### 9.2 Agent 会话完成事件（Memory Service 内部）

```text
agent.events (Fanout, durable)
  └─> agent.events.memory (durable, 绑定 fanout)
        └─ x-dead-letter-exchange: "" (默认交换机)
           x-dead-letter-routing-key: agent.events.dlq
              └─> agent.events.dlq (durable, 不消费，人工排查)
```

| 对象 | 类型 | 名称 | 说明 |
|---|---|---|---|
| 交换机 | Fanout | `agent.events` | 持久化 |
| 主队列 | Queue | `agent.events.memory` | 持久化，绑定 fanout，配置死信 |
| 死信队列 | Queue | `agent.events.dlq` | 持久化，仅人工排查 |
| 路由键 | — | 空字符串 | Fanout 忽略 routing key |

**消息体（JSON）**

```json
{
  "eventId": "12345",
  "eventType": "conversation.completed",
  "aggregateId": "<conversationId>",
  "payload": {
    "userId": 2,
    "assistantMessageId": 678,
    "shouldSummarize": true
  }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `eventId` | string | outbox 主键字符串化，消费幂等键 |
| `eventType` | string | 事件类型，当前为 `conversation.completed` |
| `aggregateId` | string | 聚合根 id（会话 id） |
| `payload.userId` | long | 用户 id |
| `payload.assistantMessageId` | long | 触发抽取的助手消息 id |
| `payload.shouldSummarize` | bool | 是否同时生成摘要 |

**可靠性**

- Outbox 与消息落库同事务；publisher 轮询 `pending` 并发布，失败退避 30/60/90 秒，3 次后 `failed`。
- 消息持久化（`delivery_mode=PERSISTENT`）、`content_type=application/json`、`message_id=eventId`。
- 消费端用 `agent_event_consumed` + PG advisory lock 保证至少一次投递下只处理一次；未知事件类型也标记已消费。

---

## 10. 初始化与迁移说明

### 10.1 MySQL 执行顺序

```bash
# 1) 全量建库建表 + 种子账号/赛季（脚本内已包含 CREATE DATABASE / USE）
mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u root -p < docs/sql/yuedong-schema.sql

# 2) 第二阶段示例数据：商品分类、商品、优惠券（可重复执行，INSERT IGNORE）
mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u root -p yuedong_product < docs/sql/phase2-seed.sql

# 3) 仅当种子中文出现乱码时执行（修正昵称、赛季名称等文本字段）
mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u root -p < docs/sql/fix-encoding.sql

# 4) 已有旧库升级到 v3.0（会清空运动记录/用户运动、删除 5 张旧表、重建 sport_record，执行前务必备份）
mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u root -p < docs/sql/patch-simplify-sport.sql

# 5) 已有旧商品库删除 subtitle / images_json 展示字段（仅执行一次，执行前备份）
mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u root -p yuedong_product < docs/sql/patch-drop-product-display-fields.sql
```

执行后校验：

```sql
SELECT COUNT(*) FROM information_schema.tables
WHERE table_schema IN ('yuedong_user','yuedong_sport','yuedong_points','yuedong_product');
-- 期望 13
```

初始化数据要点：

| 库 | 数据 |
|---|---|
| `yuedong_user` | `admin/admin123`（ADMIN）、`user/user123`（USER） |
| `yuedong_sport` | 无预置运动类型；用户首次进入需自行创建“我的运动” |
| `yuedong_points` | 1 个赛季（2026 年 11 月） |
| `yuedong_product` | 3 个分类、3 个商品（id 1001~1003）、2 张优惠券（id 2001/2002） |

> 生产环境必须删除或修改种子账号密码；赛季日期需按实际运行时间调整，否则榜单归档任务可能找不到赛季。升级脚本会清空存量运动数据，需提前备份。

### 10.2 PostgreSQL / Alembic

前置：

1. 创建数据库与账号（示例）：

```sql
CREATE USER yuedong WITH PASSWORD '******';
CREATE DATABASE yuedong_agent OWNER yuedong;
```

2. 确保 `agent/.env` 中 `POSTGRES_HOST/PORT/USER/PASSWORD/DATABASE` 正确；`alembic.ini` 的 URL 会被 `env.py` 用环境变量覆盖。

迁移命令（在 `agent/` 目录执行）：

```bash
cd agent

# 升级到最新
python -m alembic upgrade head

# 查看当前版本
python -m alembic current

# 回退一个版本
python -m alembic downgrade -1

# 修改 models.py 后生成新迁移（人工检查后再执行 upgrade）
python -m alembic revision --autogenerate -m "describe change"
```

迁移链（按执行顺序）：

| 顺序 | Revision | 内容 |
|---|---|---|
| 1 | `c0422ce7c085` | 建 `vector` 扩展；会话/消息/摘要/记忆/记忆历史/知识库 6 张表与 HNSW 索引 |
| 2 | `54a83ef8ee38` | `agent_job`、`agent_memory_decision` |
| 3 | `b88a917aaca2` | `agent_archive` |
| 4 | `f523d3d74251` | `agent_memory.last_accessed_at`、`access_count` |
| 5 | `65ca33f3a546` | `agent_conversation.generation_token` |
| 6 | `9f1c2d3e4a5b` | `pg_trgm`；`canonical_key`、`canonical_source`、决策表匹配字段、`agent_memory_key_alias`、trgm/部分唯一索引、首批别名种子 |
| 7 | `b7c8d9e0f1a2` | 补齐别名同义词（昵称、膝盖不适、每周训练次数等） |
| 8 | `c3d4e5f6a7b8` | 修正 `nickname` 等别名统一到 `profile.name` |
| 9 | `e3f4a5b6c7d8` | `agent_outbox`、`agent_event_consumed` |

校验：

```sql
SELECT COUNT(*) FROM information_schema.tables
WHERE table_schema = 'public';
-- 期望 12（不含 alembic_version）
```

### 10.3 启动时数据准备

- 知识库：`knowledge_ingest_on_startup=true` 时启动预热，把 `knowledge/` 文档切块并写入 `knowledge_chunk`；模型 `BAAI/bge-small-zh-v1.5`，输出 512 维。
- 档存储：`archive_backend=local` 时写入 `agent/data/archive`；配置 S3 时写对象存储。
- RabbitMQ：`rabbitmq_enabled=false` 时使用进程内 `agent_job`，开启后 `conversation.completed` 走 outbox + MQ。

---

## 11. 已知差异与注意事项

> 以下差异均以 DDL / `models.py` 为准记录；修改代码时请同步本表。

| # | 差异 / 注意事项 | 影响 | 建议 |
|---|---|---|---|
| 1 | `yuedong-schema.sql` 文件头只列了 sport/points/product 三个库，`yuedong_user` 为后续补充 | 无功能影响，仅注释滞后 | 建库时不要漏掉 `yuedong_user`；本文档已按四库描述 |
| 2 | 运动名称完全由用户创建，系统无默认运动类型 | 新用户运动列表为空，需先新增“我的运动”才能提交记录 | 前端已提供空状态引导；不要预置全局运动字典 |
| 3 | 运动积分结算为 0 分时不写流水 | 无法从账本区分“未结算”和“结算为 0 分” | 前端按“时长不足 / 当日上限 / 计算中”推断；如需强一致可后续加结算标记 |
| 4 | `sport_points_record` 不再保存 `sport_type`，改用 `user_sport_id` | 旧代码/报表若引用 `sport_type` 会编译或查询失败 | 统一改为 `user_sport_id`，类型名通过 `user_sport.name` 回显 |
| 5 | `points_type=3`（连续签到奖励）在 DDL 中定义，但实现把基础分与连续奖励合并为一笔类型 2 | 类型 3 实际不会产生 | 保留枚举兼容；如需拆分统计再改签到逻辑 |
| 6 | 购物支付不返积分 | 订单支付成功不会产生积分流水，也不存在类型 5 | 产品需求明确不返；如后续要返，需新增订单支付事件与幂等键 `order:{orderId}` |
| 7 | `sport_record` 只保留时长，不含距离、卡路里、起止时间、审核状态 | 无法按距离/卡路里统计，也无法做人工审核 | 当前定位为轻量打卡；如需审核或运动明细再扩表 |
| 8 | 删除运动记录为物理删除 | 历史记录不可追溯，只留下负数调整流水 | 需要留痕时改为逻辑删除并保留记录快照 |
| 9 | 管理端运动记录只读，已移除审核与积分规则页面 | 管理员不能修改/作废用户记录 | 如恢复审核能力，需重建审核表与状态字段 |
| 10 | `sport_order.status` 3（已完成）、4（已退款）在 DDL 中定义，当前实现只写 0/1/2 | 查询/报表需容忍不存在的状态 | 接入真实支付/退款后再实现流转 |
| 11 | `coupon.status` 1（待发放）、2（未开始）、4（已结束）在 DDL 中定义，当前实现只用 3（发放中）/5（暂停） | 后台状态筛选需按实际使用范围提示 | 保持现有两态；如需完整生命周期再补定时任务 |
| 12 | PostgreSQL 表的默认值大多在 SQLAlchemy 应用层，迁移未设置 `server_default`；仅 `agent_outbox.status/attempts` 有数据库默认值 | 绕过 ORM 的直接 SQL 插入必须显式赋值 | 运维脚本插入时补齐 `created_at`、`status`、`attempts` 等字段 |
| 13 | `sport_sign_record` 已删除与 `uk_user_date` 重复的 `idx_user_date`，并新增 `idx_sign_date(sign_date)` | 按月清理按单列范围删除，缺该索引会退化为全表扫描 | 已通过 `patch-simplify-sign-record.sql` 处理 |
| 14 | `sport_order.coupon_ids` 用逗号分隔字符串保存用户券 id，当前一次最多一张 | 多券场景无法做外键/索引关联，统计困难 | 多券上线前改为 `sport_order_coupon` 关联表 |
| 15 | `user_coupon.request_id`、`sport_order.request_id`、`agent_message.client_message_id` 可为 NULL，唯一索引允许多个 NULL | 历史数据/手工数据可重复 NULL，不会报错 | 新写入路径应始终生成非空幂等号 |
| 16 | `product_category.id` 无 `AUTO_INCREMENT`，由种子/手工指定；实体使用 `IdType.INPUT` | 新增分类必须显式给 id | 避免与已有种子 id 冲突 |
| 17 | `OrderService.cancelInternal` 更新订单状态时未检查影响行数 | 极端并发取消同一订单时可能重复回补库存 | 建议判断 `update` 返回行数，只有 1 才回补库存/退券 |
| 18 | `agent_memory.confidence` 为 `numeric(3,2)`，理论上限 9.99，业务约定 0.00~1.00 | 非法写入不会被数据库拒绝 | 应用层保持校验；必要时加 `CHECK (confidence >= 0 AND confidence <= 1)` |
| 19 | 签到 Redis BitMap 未设置显式 TTL，且 Redis 位一旦置位不随 MySQL 事务回滚 | 当天失败后不能重新签到；位图长期占用内存 | 按「宁可少发」接受；如需清理，按 `yyyyMM` 前缀制定归档策略 |
| 20 | `sport_points_record` 与 `sport_board` 分属账本与归档，Redis ZSet 是实时榜 | Redis 丢数据会导致榜单短时缺失 | 依赖每日 03:00 重建；赛季结束及时固化为 `sport_board` |

---

**文档结束**。如需变更表结构，请先修改 DDL / `models.py`，再更新本文件与迁移脚本，保持三者一致。
