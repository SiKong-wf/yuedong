# 悦动运动打卡平台 RESTful API 设计文档

| 项目 | 内容 |
| --- | --- |
| 项目名称 | 悦动运动打卡与积分平台（yuedong） |
| 文档版本 | v1.0.0（设计稿） |
| 生成日期 | 2026-11-24 |
| 文档定位 | 对外接口的 **RESTful 设计目标**，不是当前代码实现说明 |
| 输入基线 | `docs/exports/api.md`（Spring 接口 44 个 + Agent 接口 13 个） |
| 新接口总数 | 57 个（Spring 域 45 个，其中 1 个为设计新增；Agent 12 个） |
| 映射条数 | 旧接口 57 条逐条映射（Spring 44 + Agent 13） |

> **重要声明**
>
> 1. 本文只重构**接口文档**，不改动任何源码。当前仓库代码仍是原有 RPC 风格（`/api/auth/login`、`/api/sport/records/page`、`PUT /api/admin/records/{id}/audit` 等），并未实现本文路径。
> 2. 本文描述的是**目标状态**：统一版本前缀 `/api/v1`、资源化路径、标准 HTTP 方法与状态码、标准分页与错误体。
> 3. 本文不改变任何业务字段的含义与业务规则：金额仍为「分」、距离仍为「米」、时长仍为「秒」、积分类型/订单状态/券状态等枚举取值与原文档完全一致；字段名保持 camelCase（`sportType`、`distance`、`payAmount` 等）。
> 4. 为满足 REST 语义而必须新增的能力（登出）已显式标注「设计新增，当前未实现」，不存在未标注的凭空新增。
> 5. 文末 §5 给出旧接口的**完整逐条映射表**（44 条 Spring + 13 条 Agent），§6 给出落地顺序，§7 给出每个新接口的实现状态，可直接按表施工。

---

## 目录

- [1. 设计目标与现状差异](#1-设计目标与现状差异)
- [2. RESTful 设计规范](#2-restful-设计规范)
  - [2.1 版本与命名空间](#21-版本与命名空间)
  - [2.2 资源命名](#22-资源命名)
  - [2.3 HTTP 方法语义](#23-http-方法语义)
  - [2.4 资源层级](#24-资源层级)
  - [2.5 查询、分页、排序与过滤](#25-查询分页排序与过滤)
  - [2.6 成功响应约定](#26-成功响应约定)
  - [2.7 错误模型与状态码](#27-错误模型与状态码)
  - [2.8 鉴权](#28-鉴权)
  - [2.9 幂等](#29-幂等)
  - [2.10 限流](#210-限流)
- [3. 资源模型总览](#3-资源模型总览)
- [4. 接口设计](#4-接口设计)
  - [4.1 认证与用户](#41-认证与用户)
  - [4.2 运动类型与积分规则](#42-运动类型与积分规则)
  - [4.3 运动记录](#43-运动记录)
  - [4.4 管理端审核](#44-管理端审核)
  - [4.5 积分](#45-积分)
  - [4.6 签到](#46-签到)
  - [4.7 赛季与榜单](#47-赛季与榜单)
  - [4.8 商品](#48-商品)
  - [4.9 优惠券](#49-优惠券)
  - [4.10 订单](#410-订单)
  - [4.11 Agent](#411-agent)
- [5. 旧 → 新映射表](#5-旧--新映射表)
- [6. 落地建议](#6-落地建议)
- [7. 实现状态](#7-实现状态)

---

## 1. 设计目标与现状差异

### 1.1 目标

| 维度 | 当前实现（RPC 风格） | 设计目标（RESTful） |
| --- | --- | --- |
| 版本 | 无版本段，`/api/...` | 统一 `/api/v1`；Agent `/api/v1/agent`；内部 `/internal/v1` |
| 资源命名 | `/sport/records/page`、`/boards/total/my-rank` | `/sport-records`、`/seasons/{seasonId}/leaderboard/me` |
| 动作 | `PUT /admin/records/{id}/audit`、`DELETE /sport/records/{id}` 表示申诉 | `POST /admin/sport-records/{id}/reviews`、`POST /sport-records/{id}/appeals` |
| 分页 | `pageNo`（从 1 起）/ `pageSize`，返回 `{total,pages,list}` | `page`（从 0 起）/ `size`，返回 `{items,page,size,total,totalPages}` |
| 响应 | 统一包 `{code,msg,data}`，业务失败仍 HTTP 200 | 直接返回资源或 `{data,meta}`；错误走 HTTP 状态码 + `{error,traceId}` |
| 幂等 | 业务字段 `clientRecordNo` / `requestId` / `client_message_id` | 标准请求头 `Idempotency-Key`（保留旧字段兼容） |
| 鉴权 | `Authorization: Bearer <JWT>`、`X-Internal-Token` | 保持不变，仅统一作用域 |

### 1.2 不变量

以下内容在重构中**不得改变**：

- 业务字段名与含义（camelCase、单位、精度）。
- 枚举取值：运动记录状态 `0/1/2/3`、积分类型 `1/2/3/4`、订单状态 `0/1/2/3/4`、优惠券模板状态 `1/2/3/4/5`、用户券状态 `1/2/3`、赛季状态 `0/1/2`、商品状态 `0/1`、优惠类型 `1/2/3/4`。
- 业务规则：积分计算、日上限 100、签到阶梯奖励、领券三层并发控制、订单状态机、榜单 ZSet 与每日重建。
- 服务边界与数据归属：user / sport / points / product 四个业务服务 + Python Agent。

### 1.3 统计口径

| 域 | 旧接口 | 新接口 | 说明 |
| --- | --- | --- | --- |
| 认证与用户 | 4 | 5 | 新增登出（设计新增） |
| 运动类型与积分规则 | 5 | 5 | 规则资源化 |
| 运动记录 | 4 | 4 | 删除改为申诉子资源 |
| 管理端审核 | 2 | 2 | 审核动作改为审核记录 |
| 积分 | 2 | 2 | 资源化命名 |
| 签到 | 2 | 2 | `check-ins` 资源 |
| 赛季与榜单 | 6 | 6 | 榜单挂到赛季下 |
| 商品 | 7 | 7 | 分类独立资源 |
| 优惠券 | 7 | 7 | 领券改为 claims |
| 订单 | 5 | 5 | 支付/取消改子资源 |
| Agent | 13 | 12 | 流式与非流式合并为同一消息创建接口，按 `Accept` 协商 |
| **合计** | **57** | **57** | 44+1 新增 与 13 合并为 12，总量持平 |

---

## 2. RESTful 设计规范

### 2.1 版本与命名空间

| 命名空间 | 前缀 | 说明 |
| --- | --- | --- |
| 业务开放接口 | `/api/v1` | 所有用户端与管理员接口 |
| 管理端 | `/api/v1/admin` | 必须 `role=ADMIN` |
| Agent | `/api/v1/agent` | Python FastAPI 服务 |
| 服务内部 | `/internal/v1` | 不经网关，`X-Internal-Token` 校验 |

- 版本号只出现在路径第一段 `v1`，资源内不再出现版本。
- 破坏性升级时新增 `/api/v2` 并行，不修改 `v1` 语义。
- 旧 `/api/**`（无版本）在兼容期保留，见 §6.4。

### 2.2 资源命名

- 资源使用**复数名词 + kebab-case**：`/sport-records`、`/points-rules`、`/user-coupons`、`/product-categories`、`/check-ins`、`/memory-forget-candidates`。
- 路径段中**禁止**出现 `get`、`list`、`create`、`update`、`delete`、`query`、`page`、`audit`、`pay`、`cancel` 等动词。
- 子资源动作使用**名词化子资源**：`/appeals`（申诉）、`/reviews`（审核）、`/payments`（支付）、`/cancellations`（取消）、`/claims`（领取）、`/publication`（发放）、`/suspension`（暂停）、`/closure`（结束）、`/archives`（归档）。
- 资源标识统一路径参数：`{id}`、`{seasonId}`、`{couponId}`。除 `seasonId` 外一律使用 `{id}`。
- 路径全小写；唯一例外是 `/api/v1/agent/conversations/{id}/messages` 的会话 id 为字符串（沿用上游 UUID/字符串 id）。

### 2.3 HTTP 方法语义

| 方法 | 语义 | 本设计中的用法 | 成功状态码 |
| --- | --- | --- | --- |
| `GET` | 查询，安全且幂等 | 所有读取、列表、详情、我的排名 | 200 |
| `POST` | 创建资源或创建子资源动作 | 登录会话、注册、提交记录、申诉、审核、领券、下单、支付、取消、签到、发放、暂停、结束、归档、发消息 | 201（创建）/ 200（返回资源的动作） |
| `PATCH` | 局部更新 | 修改规则、商品、上下架、会话标题、记忆以外的状态变更 | 200 |
| `PUT` | 全量替换 | 本设计不使用（原 `PUT` 全部降级为 `PATCH` 或 `POST` 子资源） | — |
| `DELETE` | 删除（含软删除） | 登出会话、删除会话、删除记忆 | 204 |

- `DELETE` 语义在本文中只表示「删除/失效」，**不再复用为申诉**（原 `DELETE /api/sport/records/{id}` 表示申诉，见 §5）。
- 软删除同样返回 `204 No Content`，需要回执时返回 `200` + 资源。
- 所有 `POST` 创建成功返回 `201 Created` 并带 `Location` 头；创建子资源动作若同时返回被更新资源，使用 `201`（新建子资源）或 `200`（纯状态动作）。

### 2.4 资源层级

层级不超过三层，父子关系表达归属：

```
/seasons/{seasonId}/leaderboard
/seasons/{seasonId}/leaderboard/me
/sport-records/{id}/appeals
/orders/{id}/payments
/orders/{id}/cancellations
/coupons/{couponId}/claims
/users/me/coupons
/admin/coupons/{id}/publication
/agent/conversations/{id}/messages
/agent/conversations/{id}/archives
```

- 不允许：`/sport/records`、`/boards/total`、`/admin/records/{id}/audit`。
- 数据归属由服务端从登录态解析，路径与 Query 中的 `userId` 一律不作为越权依据。

### 2.5 查询、分页、排序与过滤

**分页参数（所有集合接口）**

| 参数 | 类型 | 必填 | 默认 | 约束 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `page` | int | 否 | 0 | `>=0` | 页码，**从 0 开始** |
| `size` | int | 否 | 10 | `1~100` | 每页条数，超过 100 按 100 处理（上限 `size<=100`） |
| `sort` | string | 否 | 见各接口 | 白名单 | 格式 `字段,asc` 或 `字段,desc`，如 `sort=createTime,desc` |

**分页响应（统一）**

```json
{
  "items": [],
  "page": 0,
  "size": 10,
  "total": 0,
  "totalPages": 0
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array | 当前页数据；无数据为 `[]` |
| `page` | int | 当前页，从 0 开始 |
| `size` | int | 实际生效的每页条数 |
| `total` | long | 总记录数 |
| `totalPages` | int | 总页数；`total=0` 时为 0 |
| `season` / `me` 等 | object | 仅榜单等复合资源在标准五字段之外追加只读元数据，**不替换**五字段 |

**过滤**：使用资源字段名，如 `sportType`、`status`、`categoryId`、`type`、`keyword`；时间区间统一用 `from` / `to`（`yyyy-MM-dd HH:mm:ss` 或 `yyyy-MM-dd`，按资源定义），对应旧参数见 §5 的「变化说明」。

**排序白名单**

| 资源 | 允许排序字段 | 默认 |
| --- | --- | --- |
| `/sport-records` | `startTime`、`createTime` | `startTime,desc` |
| `/admin/sport-records` | `createTime`、`startTime` | `createTime,desc` |
| `/points/transactions` | `createTime`、`bizDate` | `createTime,desc` |
| `/orders` | `createTime`、`payTime` | `createTime,desc` |
| `/products` | `createTime`、`price`、`sold` | `createTime,desc` |
| `/admin/products` | `createTime`、`price`、`stock`、`sold` | `createTime,desc` |
| `/users/me/coupons` | `createTime`、`termEndTime` | `createTime,desc` |
| `/seasons/{seasonId}/leaderboard` | `points`、`rank` | `rank,asc` |
| `/admin/coupons` | `createTime`、`issueBeginTime` | `createTime,desc` |
| `/admin/seasons` | `id`、`beginDate` | `id,desc` |
| `/agent/conversations` | 仅 `lastMessageAt` | `lastMessageAt,desc` |
| `/agent/conversations/{id}/messages` | 仅 `seq`（游标 `beforeSeq`） | `seq,asc` |

白名单外的 `sort` 返回 `400 invalid_sort_field`，不做静默忽略。

**Agent 分页例外**：Agent 会话/消息/记忆沿用上游「上限 + 游标」模型（`limit`、`beforeSeq`），不提供 `page`/`total`（底层无 offset 与总数）。其集合响应统一为 `{items, limit}`，与 Spring 域的五字段分页区分，详见 §4.11。

### 2.6 成功响应约定

- **单资源**：直接返回资源 JSON，不再包 `{code:200,msg:"OK",data:...}`。
- **复合资源**：返回 `{data, meta}`，`meta` 放分页以外的只读信息。
- **集合**：分页返回 §2.5 五字段；小字典（运动类型、积分规则、商品分类、赛季列表、可领券、管理端券列表）直接返回数组。
- **空响应**：删除成功 `204` 无 body；状态动作可返回 `200` + 资源。
- **兼容旧前端**：允许在网关/BFF 增加「响应适配层」，把新响应包装回 `{code,msg,data}` 并把 HTTP 200 化；该适配层是过渡手段，不属于 `v1` 契约（见 §6.4）。

### 2.7 错误模型与状态码

**错误体（所有非 2xx）**

```json
{
  "error": {
    "code": "SPORT_RECORD_DUPLICATE",
    "message": "该运动记录已提交，请勿重复提交",
    "details": [
      { "field": "clientRecordNo", "reason": "duplicate" }
    ]
  },
  "traceId": "9f1c2a7d4b8e4f61"
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `error.code` | string | 稳定机器码，大写下划线；同一语义不随文案变化 |
| `error.message` | string | 面向用户的中文提示 |
| `error.details` | array | 字段级原因；无则为 `[]` 或省略 |
| `traceId` | string | 链路 id，取 `X-Request-Id` 或网关生成，便于排障 |

**状态码使用规则**

| HTTP | 语义 | 适用 |
| --- | --- | --- |
| 200 | 成功 | 查询、更新、返回资源的动作 |
| 201 | 已创建 | 注册、提交记录、申诉、审核、签到、领券、下单、支付、取消、创建商品/券/赛季/会话/归档 |
| 204 | 成功无内容 | 登出、删除会话、删除记忆 |
| 400 | 请求语法/参数格式错误 | JSON 解析失败、类型错误、必填缺失、`@Valid` 失败、非法 `sort`、非法 `month` |
| 401 | 未认证 | 缺少/无效 Bearer、令牌过期、取不到用户身份 |
| 403 | 已认证无权限 | 非 ADMIN 访问 `/api/v1/admin/**`、内部令牌错误 |
| 404 | 资源不存在 | 记录/订单/会话/记忆/归档/商品/券/赛季/用户不存在；他人资源统一按不存在处理 |
| 409 | 状态冲突/重复 | 用户名重复、赛季名重复、规则重复、重复签到、重复记录、库存不足、券不可用、订单状态不允许、会话忙、重复消息、租约失效 |
| 422 | 语义校验失败 | 结束时间不晚于开始、距离/时长非正、赛季结束早于开始、审核 decision 非法、引用对象不存在（运动类型/分类） |
| 429 | 限流 | 网关限流、领券短锁 |
| 500 | 服务内部错误 | 未捕获异常、并发唯一索引冲突 |
| 503 | 依赖不可用 | Agent 的 Memory Service / LLM / MCP 不可用 |

**旧业务码 → 新错误码映射**

| 旧 code | 新 HTTP | 新 `error.code` | 说明 |
| --- | --- | --- | --- |
| 400 | 400 | `VALIDATION_FAILED` | 参数校验 |
| 400 | 422 | `SPORT_DATA_INVALID` | 原 40002：运动数据非法 |
| 400 | 422 | `INVALID_REVIEW_DECISION` | 审核动作非 1/2 |
| 400 | 422 | `SEASON_DATE_INVALID` | 结束日期早于开始 |
| 400 | 422 | `SPORT_TYPE_NOT_FOUND` | 运动类型不存在/无启用规则 |
| 400 | 422 | `CATEGORY_NOT_FOUND` | 商品分类不存在 |
| 401 | 401 | `UNAUTHENTICATED` | 未登录/密码错误（登录失败统一） |
| 403 | 403 | `FORBIDDEN` | 非管理员/内部令牌错误 |
| 404 | 404 | `NOT_FOUND` | 通用不存在 |
| 40401 | 404 | `USER_NOT_FOUND` | 用户不存在 |
| 40402 | 404 | `SEASON_NOT_FOUND` | 赛季不存在 |
| 40403 | 404 | `PRODUCT_NOT_FOUND` | 商品不存在或下架 |
| 40404 | 404 | `COUPON_NOT_FOUND` | 券模板不存在或未发放 |
| 40001 | 409 | `SPORT_RECORD_DUPLICATE` | 重复 `clientRecordNo` |
| 40003 | — | `DAILY_POINTS_LIMIT` | 设计保留；当前实现静默截断，不返回 |
| 40004 | 422 | `RECORD_STATUS_INVALID` | 已失效记录再次申诉 |
| 40005 | 409 | `CHECK_IN_DUPLICATE` | 今日已签到 |
| 409 | 409 | `USERNAME_CONFLICT` / `SEASON_NAME_CONFLICT` / `POINTS_RULE_CONFLICT` / `STOCK_INSUFFICIENT` / `COUPON_UNAVAILABLE` / `ORDER_STATE_CONFLICT` | 按语义细分 |
| 42900 | 429 | `RATE_LIMITED` | 限流/领券短锁 |
| 500 | 500 | `INTERNAL_ERROR` | 未捕获异常 |
| — | 503 | `DEPENDENCY_UNAVAILABLE` | Agent 依赖不可用 |
| — | 409 | `CONVERSATION_BUSY` / `DUPLICATE_MESSAGE` / `LEASE_LOST` | Agent 冲突细分 |

### 2.8 鉴权

| 场景 | 凭据 | 校验方 | 失败响应 |
| --- | --- | --- | --- |
| 用户接口 | `Authorization: Bearer <JWT>` | 网关 `JwtAuthFilter`，注入 `X-User-Id` / `X-Username` / `X-User-Role` | 401 `UNAUTHENTICATED` |
| 管理端 `/api/v1/admin/**` | JWT + `role=ADMIN` | 网关，先剥离客户端伪造的 `X-User-Id` 等头 | 403 `FORBIDDEN` |
| 内部 `/internal/v1/**` | `X-Internal-Token: <token>` | 服务自身，与 `yuedong.internal.token` 比对 | 403 `FORBIDDEN` |
| Agent | Bearer + 网关注入 `X-User-Id` | 网关 + Agent；对话类接口把 Bearer 透传给 MCP | 401 `UNAUTHENTICATED` |

- 公开路径（无需登录）：`POST /api/v1/auth/sessions`、`POST /api/v1/users`、`GET /api/v1/sport-types`、`GET /api/v1/points-rules`、`GET /api/v1/product-categories`、`GET /api/v1/products/**`、`GET /api/v1/seasons/**`。
- 可选登录：`GET /api/v1/seasons/{seasonId}/leaderboard`、`/leaderboard/me`（登录时附带我的排名）。
- 服务端只信任网关注入的 `X-User-Id`，不接受 Query/Body 中的 `userId` 作为身份。

### 2.9 幂等

**统一使用 `Idempotency-Key` 请求头**（字符串，建议 UUID，最长 64）。同一用户 + 同一路径 + 同一 key 在 24 小时内重复提交，返回首次结果（同状态码 + 同 body）。

| 场景 | 新幂等键 | 旧字段 | 重复提交行为 |
| --- | --- | --- | --- |
| 提交运动记录 `POST /sport-records` | `Idempotency-Key` | `clientRecordNo` | 带 `Idempotency-Key` 重复提交返回首次资源与 `201`；仅带 `clientRecordNo`（无 Header）重复提交返回 `409 SPORT_RECORD_DUPLICATE`，保持旧行为 |
| 创建订单 `POST /orders` | `Idempotency-Key` | `requestId` | 返回首次创建的订单（原实现即幂等） |
| 模拟支付 `POST /orders/{id}/payments` | `Idempotency-Key` | 无 | 已支付重复调用返回首次支付结果 |
| 领取优惠券 `POST /coupons/{couponId}/claims` | `Idempotency-Key`（可选） | 服务端生成 `user_coupon.request_id` | 5 秒内重复领取 `429 RATE_LIMITED`；超限 `409` |
| Agent 发消息 `POST /agent/conversations/{id}/messages` | `Idempotency-Key` | `client_message_id` | 会话内重复 `409 DUPLICATE_MESSAGE` |
| 积分入账（内部） | 业务键 `bizKey` | `sport:{recordId}` / `sign:{date}` / `adjust:{recordId}` | 已存在则忽略 |

兼容规则：
- 请求同时携带 `Idempotency-Key` 与旧字段且值不一致 → `422 IDEMPOTENCY_KEY_CONFLICT`。
- 只带旧字段时，服务端以旧字段值作为幂等键，行为与当前实现一致。
- `clientRecordNo` 仍作为资源属性在 `SportRecord` 响应中返回，不因迁到请求头而丢失。

### 2.10 限流

| 路径 | 限额 | 窗口 | 超限 |
| --- | --- | --- | --- |
| `POST /api/v1/auth/sessions` | 5 次 | 1 分钟 / IP | 429 `RATE_LIMITED` + `Retry-After` |
| 其他 `/api/v1/**`（`/actuator` 除外） | 120 次 | 1 分钟 / IP | 429 `RATE_LIMITED` |
| 领券（服务层短锁） | 同一用户同一券 5 秒 | — | 429 `RATE_LIMITED` |

Redis 不可用时 fail-open（放行），与当前实现一致。

---

## 3. 资源模型总览

### 3.1 资源清单

| 资源 | 集合路径 | 归属服务 | 底层存储 | 说明 |
| --- | --- | --- | --- | --- |
| User | `/api/v1/users` | user | `yd_user` | 用户 |
| SportType | `/api/v1/sport-types` | sport | `sport_type` | 运动类型 |
| PointsRule | `/api/v1/points-rules` | sport | `sport_points_rule` | 积分规则，1 类型 1 条 |
| SportRecord | `/api/v1/sport-records` | sport | `sport_record` | 运动记录 |
| SportRecordAppeal | `/api/v1/sport-records/{id}/appeals` | sport | `sport_record`（`status=2`） | 逻辑子资源，无独立表 |
| SportRecordReview | `/api/v1/admin/sport-records/{id}/reviews` | sport | `sport_record_audit` | 审核记录，只追加 |
| PointsTransaction | `/api/v1/points/transactions` | points | `sport_points_record` | 积分流水 |
| DailyPointsSummary | `/api/v1/points/daily-summary` | points | `sport_points_record` 聚合 | 按日聚合视图 |
| CheckIn | `/api/v1/check-ins` | points | `sport_sign_record` + Redis BitMap | 签到 |
| Season | `/api/v1/seasons` | points | `sport_season` | 赛季 |
| LeaderboardEntry | `/api/v1/seasons/{seasonId}/leaderboard` | points | Redis ZSet + `sport_board` | 榜单条目 |
| ProductCategory | `/api/v1/product-categories` | product | `product_category` | 商品分类 |
| Product | `/api/v1/products` | product | `product` | 商品 |
| Coupon | `/api/v1/coupons/available`（用户端）、`/api/v1/admin/coupons`（管理端） | product | `coupon` | 券模板 |
| UserCoupon | `/api/v1/users/me/coupons` | product | `user_coupon` | 用户券 |
| Order | `/api/v1/orders` | product | `sport_order` | 订单 |
| OrderItem | 内嵌于 Order | product | `sport_order_item` | 订单明细 |
| Payment | `/api/v1/orders/{id}/payments` | product | `sport_order.status/pay_time` | 逻辑子资源，无独立支付表 |
| AgentConversation | `/api/v1/agent/conversations` | agent | `agent_conversation` | 会话 |
| AgentMessage | `/api/v1/agent/conversations/{id}/messages` | agent | `agent_message` | 消息 |
| AgentMemory | `/api/v1/agent/memories` | agent | `agent_memory` | 长期记忆 |
| AgentArchive | `/api/v1/agent/conversations/{id}/archives` | agent | `agent_archive` | 归档快照清单 |

### 3.2 关系图

```mermaid
erDiagram
    USER ||--o{ SPORT_RECORD : owns
    USER ||--o{ POINTS_TRANSACTION : has
    USER ||--o{ CHECK_IN : checks
    USER ||--o{ USER_COUPON : holds
    USER ||--o{ ORDER : places
    USER ||--o{ LEADERBOARD_ENTRY : ranks
    USER ||--o{ AGENT_CONVERSATION : talks
    USER ||--o{ AGENT_MEMORY : remembers

    SPORT_TYPE ||--|| POINTS_RULE : configured_by
    SPORT_TYPE ||--o{ SPORT_RECORD : classifies
    SPORT_RECORD ||--o{ SPORT_RECORD_APPEAL : appeals
    SPORT_RECORD ||--o{ SPORT_RECORD_REVIEW : reviews

    SEASON ||--o{ LEADERBOARD_ENTRY : contains

    PRODUCT_CATEGORY ||--o{ PRODUCT : groups
    PRODUCT ||--o{ ORDER_ITEM : ordered_as
    COUPON ||--o{ USER_COUPON : issued_as
    ORDER ||--|{ ORDER_ITEM : contains
    ORDER ||--o{ PAYMENT : paid_by

    AGENT_CONVERSATION ||--o{ AGENT_MESSAGE : contains
    AGENT_CONVERSATION ||--o{ AGENT_ARCHIVE : archived_as
```

### 3.3 公共资源字段

以下字段表是各接口响应的字段来源，接口章节只描述差异字段。

#### 3.3.1 User

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 用户 id（雪花） |
| `username` | string | 登录名 |
| `nickname` | string | 昵称 |
| `avatar` | string | 头像，可为 null |
| `role` | string | `USER` / `ADMIN` |

#### 3.3.2 SportType

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | int | 类型 id（种子指定，非自增） |
| `code` | string | 类型编码，唯一 |
| `name` | string | 名称 |
| `unit` | string | `KM` / `MIN` |
| `icon` | string | 图标 |
| `sort` | int | 排序值，升序 |
| `status` | int | 1 启用、0 停用 |
| `createTime` | string | ISO-8601 |
| `updateTime` | string | ISO-8601 |

#### 3.3.3 PointsRule

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 规则 id |
| `sportType` | int | 运动类型 id，一类型一规则 |
| `unitValue` | int | 每多少个单位计一次分 |
| `unit` | string | `KM` / `MIN` |
| `pointsPerUnit` | int | 每单位积分 |
| `singleCap` | int | 单次上限，0 不限 |
| `dailyCap` | int | 每日上限，0 不限 |
| `status` | int | 1 启用、0 停用 |
| `remark` | string | 备注 |
| `createTime` | string | ISO-8601 |
| `updateTime` | string | ISO-8601 |

#### 3.3.4 SportRecord

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 记录 id |
| `userId` | long | 所属用户 id |
| `sportType` | int | 运动类型 id |
| `sportTypeName` | string | 运动类型名称 |
| `distance` | int | 距离（米） |
| `duration` | int | 时长（秒） |
| `calories` | int | 卡路里 |
| `points` | int | 按规则计算的原始积分 |
| `clientRecordNo` | string | 客户端幂等号 |
| `startTime` | string | `yyyy-MM-dd HH:mm:ss` |
| `endTime` | string | `yyyy-MM-dd HH:mm:ss` |
| `status` | int | 0 待计算、1 已计分、2 审核中、3 已失效 |
| `remark` | string | 备注/申诉原因 |
| `createTime` | string | `yyyy-MM-dd HH:mm:ss` |

#### 3.3.5 SportRecordAppeal（逻辑子资源）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `recordId` | long | 被申诉记录 id |
| `status` | int | 固定 `2`（审核中） |
| `remark` | string | 备注，沿用记录 `remark` |

> 当前无独立申诉表；申诉即把 `sport_record.status` 置 2。本资源只用于表达创建结果，不虚构存储。

#### 3.3.6 SportRecordReview

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 审核流水 id（自增） |
| `recordId` | long | 被审核记录 id |
| `adminId` | long | 管理员 id |
| `decision` | string | `APPROVE` / `INVALIDATE` |
| `action` | int | 兼容字段：1 通过、2 判定无效（由 `decision` 推导） |
| `beforeStatus` | int | 审核前状态 |
| `afterStatus` | int | 审核后状态（1 或 3） |
| `reason` | string | 审核原因，可为 null |
| `createTime` | string | ISO-8601 |

#### 3.3.7 DailyPointsSummary / PointsTypeStat

`DailyPointsSummary`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `date` | string | 汇总日期 `yyyy-MM-dd`（新增字段，标识查询日） |
| `totalPoints` | int | 当日积分合计（含负数调整） |
| `items` | array | 固定 3 条：运动、签到、调整 |

`PointsTypeStat`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `type` | int | 1 运动、2 签到、4 调整 |
| `typeName` | string | 类型中文名 |
| `points` | int | 当日该类型积分 |
| `maxPoints` | int | 日上限；仅运动有值（默认 100），其余 0 |

#### 3.3.8 PointsTransaction

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 流水 id |
| `pointsType` | int | 1 运动、2 签到、3 连续奖励、4 调整 |
| `pointsTypeName` | string | 类型中文名 |
| `points` | int | 变动值，负数为扣回 |
| `bizDate` | string | 业务日期 `yyyy-MM-dd` |
| `remark` | string | 备注 |
| `createTime` | string | `yyyy-MM-dd HH:mm:ss` |

#### 3.3.9 CheckIn / CheckInCalendar

`CheckIn`（签到结果）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `signDays` | int | 连续签到天数（含当天） |
| `signPoints` | int | 基础分，固定 1 |
| `rewardPoints` | int | 连续阶梯奖励 |
| `totalPoints` | int | 本次合计 |

`CheckInCalendar`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `month` | string | `yyyy-MM` |
| `signedDays` | array\<int\> | 已签到日期（1 起，升序） |
| `continuousDays` | int | 截至该月连续天数；最近签到不在该月时为 0 |

#### 3.3.10 Season

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | int | 赛季 id |
| `name` | string | 名称，唯一 |
| `beginDate` | string | `yyyy-MM-dd` |
| `endDate` | string | `yyyy-MM-dd` |
| `status` | int | 0 未开始、1 进行中、2 已结束 |
| `createTime` | string | ISO-8601（仅管理端返回） |
| `updateTime` | string | ISO-8601（仅管理端返回） |

#### 3.3.11 LeaderboardEntry

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rank` | int | 名次，1 起 |
| `userId` | long | 用户 id |
| `nickname` | string | 昵称；用户服务不可用时为 `用户{id}` |
| `avatar` | string | 头像，可为 null |
| `points` | int | 赛季累计积分 |

#### 3.3.12 ProductCategory / Product

`ProductCategory`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 分类 id（手工指定） |
| `name` | string | 分类名 |
| `sort` | int | 排序值 |
| `status` | int | 0 停用、1 启用 |
| `createTime` | string | ISO-8601 |
| `updateTime` | string | ISO-8601 |

`Product`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 商品 id |
| `categoryId` | long | 分类 id |
| `categoryName` | string | 分类名 |
| `name` | string | 商品名 |
| `subtitle` | string | 副标题 |
| `price` | int | 单价（分） |
| `stock` | int | 库存 |
| `sold` | int | 已售 |
| `coverUrl` | string | 封面 |
| `images` | array\<string\> | 轮播图（仅详情返回） |
| `detail` | string | 图文详情（仅详情返回） |
| `status` | int | 0 下架、1 上架 |

#### 3.3.13 Coupon / UserCoupon

`Coupon`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 券模板 id |
| `name` | string | 券名 |
| `discountType` | int | 1 每满减、2 折扣、3 无门槛立减、4 满减 |
| `discountValue` | int | 优惠值；满减为金额（分），折扣为折扣率（80=8 折） |
| `thresholdAmount` | int | 门槛（分） |
| `maxDiscountAmount` | int | 最高优惠（分），0 不限 |
| `termDays` | int | 领取后有效天数 |
| `issueBeginTime` | string | 发放开始，可为 null |
| `issueEndTime` | string | 发放结束，可为 null |
| `totalNum` | int | 发放总量 |
| `issueNum` | int | 已发放数量 |
| `userLimit` | int | 每人限领 |
| `status` | int | 1 待发放、2 未开始、3 发放中、4 已结束、5 暂停 |
| `received` | boolean | 当前用户是否已领；管理端为 null |
| `available` | boolean | 是否还有余量；管理端为 null |

`UserCoupon`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 用户券 id（旧称 `userCouponId`，下单时作为 `userCouponId` 入参） |
| `couponId` | long | 券模板 id |
| `name` | string | 券名 |
| `discountType` | int | 优惠类型 |
| `discountValue` | int | 优惠值 |
| `thresholdAmount` | int | 门槛（分） |
| `maxDiscountAmount` | int | 最高优惠（分） |
| `termBeginTime` | string | 本张券生效时间 |
| `termEndTime` | string | 本张券失效时间 |
| `status` | int | 1 未使用、2 已使用、3 已过期 |

#### 3.3.14 Order / OrderItem

`Order`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 订单 id |
| `orderNo` | string | 订单号 `YD` + 毫秒时间戳 + 4 位随机数 |
| `totalAmount` | int | 商品总额（分） |
| `discountAmount` | int | 优惠金额（分） |
| `payAmount` | int | 实付金额（分） |
| `status` | int | 0 待支付、1 已支付、2 已取消、3 已完成、4 已退款 |
| `createTime` | string | `yyyy-MM-dd HH:mm:ss` |
| `payTime` | string | 支付时间，未支付为 null |
| `items` | array | 明细 |

`OrderItem`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `productId` | long | 商品 id |
| `productName` | string | 下单时商品名快照 |
| `productCover` | string | 下单时封面快照 |
| `price` | int | 单价（分） |
| `quantity` | int | 数量 |
| `discountAmount` | int | 本行分摊优惠（分） |
| `realAmount` | int | 本行实付（分） |

#### 3.3.15 Payment（逻辑子资源）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `orderId` | long | 订单 id |
| `orderNo` | string | 订单号 |
| `payAmount` | int | 实付金额（分） |
| `status` | string | 固定 `PAID` |
| `payTime` | string | 支付时间 |

#### 3.3.16 AgentConversation / AgentMessage / AgentMemory / AgentArchive

`AgentConversation`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 会话 id |
| `title` | string | 标题 |
| `status` | string | 会话状态（上游原值） |
| `messageCount` | int | 消息数 |
| `lastMessageAt` | string | 最近活跃时间，ISO-8601 |
| `createdAt` | string | 创建时间，ISO-8601 |

`AgentMessage`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 消息 id |
| `seq` | int | 会话内序号，升序 |
| `role` | string | `user` / `assistant` |
| `content` | string | 正文 |
| `status` | string | 消息状态 |
| `steps` | array | 工具步骤 |
| `createdAt` | string | ISO-8601 |

`AgentMemory`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 记忆 id |
| `type` | string | 记忆类型 |
| `key` | string | 记忆 key |
| `canonicalKey` | string | 归一化 key |
| `canonicalSource` | string | 归一化来源 |
| `value` | string | 记忆内容 |
| `confidence` | number | 置信度 |
| `validFrom` | string | 生效时间 |
| `expiresAt` | string | 过期时间，可为 null |
| `lastAccessedAt` | string | 最近访问时间 |
| `accessCount` | int | 访问次数 |
| `sourceConversationId` | string | 来源会话 id |

`AgentArchive`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 归档 id |
| `conversationId` | string | 会话 id |
| `snapshotVersion` | int | 快照版本 |
| `objectKey` | string | 归档对象存储 key |
| `manifestKey` | string | 清单 key |
| `format` | string | 归档格式 |
| `schemaVersion` | string | 结构版本 |
| `messageFromSeq` | int | 起始消息序号 |
| `messageToSeq` | int | 结束消息序号 |
| `messageCount` | int | 消息数 |
| `sizeBytes` | long | 字节数 |
| `checksumSha256` | string | 校验和 |
| `status` | string | 归档状态 |
| `archivedAt` | string | 归档时间 |
| `expiresAt` | string | 过期时间 |

---

## 4. 接口设计

> 统一说明：
> - 「鉴权」取值：公开 / 登录 / ADMIN / 内部 / 公开（可选登录）。
> - 成功响应只列本节差异字段，其余字段见 §3.3。
> - 错误表只列该接口特有的主要错误；429 与 500 为公共兜底，不再逐条重复（登录与领券除外）。

### 4.1 认证与用户

#### AUTH-01 创建登录会话

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/auth/sessions` |
| 鉴权 | 公开 |
| 用途 | 用户名密码换取 JWT，语义上为「创建一个登录会话」 |

**Path 参数**：无。

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `username` | string | 是 | 用户名 | `@NotBlank` |
| `password` | string | 是 | 明文密码 | `@NotBlank` |

**成功响应 `201 Created`**（`Location: /api/v1/users/me`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `token` | string | JWT 原文 |
| `user` | User | 脱敏用户信息，见 §3.3.1 |

```json
{
  "token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMDAxIn0.signature",
  "user": {
    "id": 1001,
    "username": "runner",
    "nickname": "晨跑者",
    "avatar": "https://cdn.example.com/avatar/1001.png",
    "role": "USER"
  }
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 用户名为空或密码为空 |
| 401 | `UNAUTHENTICATED` | 用户不存在、被禁用或密码错误（统一提示「用户名或密码错误」） |
| 429 | `RATE_LIMITED` | 超过 5 次/分钟/IP |

#### AUTH-02 注销当前登录会话

| 项 | 值 |
| --- | --- |
| 方法 | `DELETE` |
| 路径 | `/api/v1/auth/sessions/current` |
| 鉴权 | 登录 |
| 用途 | 注销当前 JWT |
| 状态 | **设计新增，当前未实现**（原文档无登出接口） |

**Path/Query/Body**：均无。

**成功响应 `204 No Content`**：无 body。

**语义说明**：JWT 无状态，服务端当前无吊销表。落地时二选一：短期令牌 + 客户端删除本地 token；或在 Redis 维护 `jti` 黑名单直至令牌过期。两种方式都不改变现有登录逻辑。

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 缺少或无效 Bearer |

#### AUTH-03 注册用户

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/users` |
| 鉴权 | 公开 |
| 用途 | 自助注册，归入用户集合 |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `username` | string | 是 | 用户名 | `@NotBlank`，3~30 |
| `password` | string | 是 | 明文密码，服务端 BCrypt 落库 | `@NotBlank`，6~30 |
| `nickname` | string | 否 | 昵称；为空回退为用户名 | 最长 30 |

**成功响应 `201 Created`**（`Location: /api/v1/users/me`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | User | 见 §3.3.1，`role` 固定 `USER`，`avatar` 为 null |

```json
{
  "id": 1002,
  "username": "new_runner",
  "nickname": "新跑者",
  "avatar": null,
  "role": "USER"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 用户名/密码为空或长度不符 |
| 409 | `USERNAME_CONFLICT` | 用户名已存在 |
| 500 | `INTERNAL_ERROR` | 并发注册唯一索引冲突 |

#### AUTH-04 查询当前用户

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/users/me` |
| 鉴权 | 登录 |
| 用途 | 返回登录用户资料 |

**参数**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | User | 见 §3.3.1 |

```json
{
  "id": 1001,
  "username": "runner",
  "nickname": "晨跑者",
  "avatar": "https://cdn.example.com/avatar/1001.png",
  "role": "USER"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录/令牌失效 |
| 404 | `USER_NOT_FOUND` | 用户已不存在 |

#### AUTH-05 内部批量查询用户摘要

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/internal/v1/users` |
| 鉴权 | 内部（`X-Internal-Token`） |
| 用途 | 服务间批量取昵称/头像（榜单补全） |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `ids` | array\<long\> | 是 | 用户 id，支持 `ids=1,2` 或重复 `ids=1&ids=2` |

**请求头**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `X-Internal-Token` | 是 | 与 `yuedong.internal.token` 一致 |

**成功响应 `200 OK`**（裸数组，保持 Feign 契约不变）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[].id` | long | 用户 id |
| `[].username` | string | 登录名 |
| `[].nickname` | string | 昵称 |
| `[].avatar` | string | 头像，可为 null |

```json
[
  {
    "id": 1001,
    "username": "runner",
    "nickname": "晨跑者",
    "avatar": "https://cdn.example.com/avatar/1001.png"
  }
]
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | `X-Internal-Token` 缺失或不一致 |

> 说明：该接口不经网关、不做分页；批量查询语义下不套用 `{items,total}`，以免破坏 OpenFeign 反序列化。

### 4.2 运动类型与积分规则

#### SPORT-01 查询运动类型

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/sport-types` |
| 鉴权 | 公开 |
| 用途 | 前端展示可打卡的运动类型 |

**参数**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<SportType\> | 仅 `status=1`，按 `sort` 升序，见 §3.3.2 |

```json
[
  {
    "id": 1,
    "code": "RUNNING",
    "name": "跑步",
    "unit": "KM",
    "icon": "run",
    "sort": 1,
    "status": 1,
    "createTime": "2026-11-01T00:00:00",
    "updateTime": "2026-11-01T00:00:00"
  }
]
```

**主要错误**：无业务错误；可能返回 429 `RATE_LIMITED`。

#### SPORT-02 查询积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/points-rules` |
| 鉴权 | 公开 |
| 用途 | 展示计分方式 |

**参数**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<PointsRule\> | 含启用与停用，按 `sportType` 升序，见 §3.3.3 |

```json
[
  {
    "id": 10,
    "sportType": 1,
    "unitValue": 1,
    "unit": "KM",
    "pointsPerUnit": 2,
    "singleCap": 20,
    "dailyCap": 60,
    "status": 1,
    "remark": "每公里 2 分",
    "createTime": "2026-11-01T00:00:00",
    "updateTime": "2026-11-01T00:00:00"
  }
]
```

**主要错误**：无业务错误。

#### SPORT-03 管理端查询积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/admin/points-rules` |
| 鉴权 | ADMIN |
| 用途 | 规则维护页 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `sportType` | int | 否 | 按运动类型过滤 |
| `status` | int | 否 | 1 启用、0 停用；缺省返回全部 |
| `sort` | string | 否 | 白名单：`sportType`、`id`，默认 `sportType,asc` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<PointsRule\> | 见 §3.3.3，含停用 |

```json
[
  {
    "id": 10,
    "sportType": 1,
    "unitValue": 1,
    "unit": "KM",
    "pointsPerUnit": 2,
    "singleCap": 20,
    "dailyCap": 60,
    "status": 0,
    "remark": "冬季活动暂停",
    "createTime": "2026-11-01T00:00:00",
    "updateTime": "2026-11-20T10:00:00"
  }
]
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `INVALID_SORT_FIELD` | `sort` 不在白名单 |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 403 | `FORBIDDEN` | 非管理员 |

#### SPORT-04 管理端创建积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/points-rules` |
| 鉴权 | ADMIN |
| 用途 | 新增规则 |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `sportType` | int | 是 | 运动类型 id | `@NotNull`，类型必须存在 |
| `unitValue` | int | 是 | 每多少单位计一次分 | `@NotNull` |
| `unit` | string | 是 | `KM` / `MIN` | `@NotBlank` |
| `pointsPerUnit` | int | 是 | 每单位积分 | `@NotNull` |
| `singleCap` | int | 否 | 单次上限，默认 0（不限） | — |
| `dailyCap` | int | 否 | 每日上限，默认 0（不限） | — |
| `status` | int | 否 | 1 启用、0 停用，默认 1 | — |
| `remark` | string | 否 | 备注 | — |

**成功响应 `201 Created`**（`Location: /api/v1/admin/points-rules/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | PointsRule | 见 §3.3.3 |

```json
{
  "id": 11,
  "sportType": 2,
  "unitValue": 10,
  "unit": "MIN",
  "pointsPerUnit": 1,
  "singleCap": 10,
  "dailyCap": 40,
  "status": 1,
  "remark": "每 10 分钟 1 分",
  "createTime": "2026-11-24T10:00:00",
  "updateTime": "2026-11-24T10:00:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 参数校验失败 |
| 403 | `FORBIDDEN` | 非管理员 |
| 409 | `POINTS_RULE_CONFLICT` | 该运动类型已配置规则 |
| 422 | `SPORT_TYPE_NOT_FOUND` | 运动类型不存在 |

#### SPORT-05 管理端修改积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `PATCH` |
| 路径 | `/api/v1/admin/points-rules/{id}` |
| 鉴权 | ADMIN |
| 用途 | 局部或整体修改可编辑字段（原 `PUT` 全量覆盖降级为 `PATCH`） |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 规则 id |

**Body**：字段同 SPORT-04，均可选；未传字段保持原值。显式传 `null` 表示清空可空字段（`remark`）。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `unitValue` | int | 否 | 每多少单位计一次分 |
| `unit` | string | 否 | `KM` / `MIN` |
| `pointsPerUnit` | int | 否 | 每单位积分 |
| `singleCap` | int | 否 | 单次上限 |
| `dailyCap` | int | 否 | 每日上限 |
| `status` | int | 否 | 1 启用、0 停用 |
| `remark` | string | 否 | 备注 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | PointsRule | 修改后的完整资源 |

```json
{
  "id": 10,
  "sportType": 1,
  "unitValue": 1,
  "unit": "KM",
  "pointsPerUnit": 3,
  "singleCap": 30,
  "dailyCap": 90,
  "status": 1,
  "remark": "每公里 3 分",
  "createTime": "2026-11-01T00:00:00",
  "updateTime": "2026-11-24T10:10:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 参数校验失败 |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `POINTS_RULE_NOT_FOUND` | 规则不存在 |
| 409 | `POINTS_RULE_CONFLICT` | 修改后运动类型被其他规则占用 |

### 4.3 运动记录

#### RECORD-01 提交运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/sport-records` |
| 鉴权 | 登录 |
| 用途 | 创建一条运动记录，服务端计算积分并投递积分事件 |

**请求头**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `Idempotency-Key` | 条件必填 | 幂等键；与 Body 的 `clientRecordNo` 二选一，两者都不传返回 `422` |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验/约束 |
| --- | --- | --- | --- | --- |
| `sportType` | int | 是 | 运动类型 id | `@NotNull`，该类型必须有启用规则 |
| `distance` | int | 否 | 距离（米） | 规则单位为 `KM` 时必须大于 0 |
| `duration` | int | 是 | 时长（秒） | `@NotNull`；规则单位为 `MIN` 时必须大于 0 |
| `calories` | int | 否 | 卡路里，未填按 0 | — |
| `startTime` | string | 是 | 开始时间 `yyyy-MM-dd HH:mm:ss` | `@NotNull` |
| `endTime` | string | 是 | 结束时间，格式同上 | `@NotNull`，必须严格晚于 `startTime` |
| `source` | int | 否 | 1 手动、2 设备、3 第三方，默认 1 | — |
| `clientRecordNo` | string | 条件必填 | 客户端幂等号；未传 `Idempotency-Key` 时必填 | 同一用户下唯一 |
| `deviceId` | string | 否 | 设备标识 | — |

**成功响应 `201 Created`**（`Location: /api/v1/sport-records/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | SportRecord | 见 §3.3.4；创建后 `status=1` |

```json
{
  "id": 9001,
  "userId": 1001,
  "sportType": 1,
  "sportTypeName": "跑步",
  "distance": 5000,
  "duration": 1800,
  "calories": 320,
  "points": 10,
  "clientRecordNo": "20261124-1001",
  "startTime": "2026-11-24 07:00:00",
  "endTime": "2026-11-24 07:30:00",
  "status": 1,
  "remark": null,
  "createTime": "2026-11-24 07:35:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `@Valid` 失败 |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 409 | `SPORT_RECORD_DUPLICATE` | 仅带 `clientRecordNo`、无 `Idempotency-Key` 时重复提交（带 Header 则幂等回放 `201`） |
| 422 | `IDEMPOTENCY_KEY_REQUIRED` | `Idempotency-Key` 与 `clientRecordNo` 都缺失 |
| 422 | `SPORT_DATA_INVALID` | 结束不晚于开始、距离/时长非正、规则单位错误 |
| 422 | `SPORT_TYPE_NOT_FOUND` | 运动类型不存在或无启用规则 |

#### RECORD-02 分页查询我的运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/sport-records` |
| 鉴权 | 登录 |
| 用途 | 按当前用户隔离的分页列表 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`startTime`、`createTime`，默认 `startTime,desc` |
| `sportType` | int | 否 | 运动类型过滤 |
| `from` | string | 否 | 开始时间下界（对应旧 `beginTime`），`yyyy-MM-dd HH:mm:ss` |
| `to` | string | 否 | 开始时间上界（对应旧 `endTime`），格式同上 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<SportRecord\> | 见 §3.3.4 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 9001,
      "userId": 1001,
      "sportType": 1,
      "sportTypeName": "跑步",
      "distance": 5000,
      "duration": 1800,
      "calories": 320,
      "points": 10,
      "clientRecordNo": "20261124-1001",
      "startTime": "2026-11-24 07:00:00",
      "endTime": "2026-11-24 07:30:00",
      "status": 1,
      "remark": null,
      "createTime": "2026-11-24 07:35:00"
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 时间格式非法（原实现走 500，本次修正为 400） |
| 401 | `UNAUTHENTICATED` | 未登录 |

#### RECORD-03 查询运动记录详情

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/sport-records/{id}` |
| 鉴权 | 登录 |
| 用途 | 查询本人记录详情，非本人按不存在处理 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 运动记录 id |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | SportRecord | 见 §3.3.4 |

```json
{
  "id": 9001,
  "userId": 1001,
  "sportType": 1,
  "sportTypeName": "跑步",
  "distance": 5000,
  "duration": 1800,
  "calories": 320,
  "points": 10,
  "clientRecordNo": "20261124-1001",
  "startTime": "2026-11-24 07:00:00",
  "endTime": "2026-11-24 07:30:00",
  "status": 1,
  "remark": null,
  "createTime": "2026-11-24 07:35:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `NOT_FOUND` | 记录不存在或不属于当前用户 |

#### RECORD-04 提交运动记录申诉

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/sport-records/{id}/appeals` |
| 鉴权 | 登录 |
| 用途 | 对本人记录发起复核，记录置为「审核中」；**取代原 `DELETE /api/sport/records/{id}`** |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 运动记录 id |

**Body**：无（沿用当前实现：申诉不接收原因；如需原因，写入记录 `remark` 的能力由管理端审核接口提供）。

**成功响应 `201 Created`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `recordId` | long | 被申诉记录 id |
| `status` | int | 固定 2（审核中） |
| `remark` | string | 记录当前备注，可为 null |

```json
{
  "recordId": 9001,
  "status": 2,
  "remark": null
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `NOT_FOUND` | 记录不存在或非本人 |
| 422 | `RECORD_STATUS_INVALID` | 记录已失效（`status=3`），不允许再次申诉 |

> 语义变化：`DELETE /api/v1/sport-records/{id}` 在本设计中**不提供**，删除语义只保留给确实具备删除能力的资源。

### 4.4 管理端审核

#### REVIEW-01 管理端分页查询运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/admin/sport-records` |
| 鉴权 | ADMIN |
| 用途 | 全量记录检索与审核入口 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`startTime`，默认 `createTime,desc` |
| `userId` | long | 否 | 指定用户 |
| `status` | int | 否 | 0 待计算、1 已计分、2 审核中、3 已失效 |
| `sportType` | int | 否 | 运动类型 |
| `from` | string | 否 | 开始时间下界（对应旧 `beginTime`） |
| `to` | string | 否 | 开始时间上界（对应旧 `endTime`） |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<SportRecord\> | 见 §3.3.4，不做用户隔离 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 9001,
      "userId": 1001,
      "sportType": 1,
      "sportTypeName": "跑步",
      "distance": 5000,
      "duration": 1800,
      "calories": 320,
      "points": 10,
      "clientRecordNo": "20261124-1001",
      "startTime": "2026-11-24 07:00:00",
      "endTime": "2026-11-24 07:30:00",
      "status": 2,
      "remark": "数据异常，申请复核",
      "createTime": "2026-11-24 07:35:00"
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 时间格式非法 |
| 403 | `FORBIDDEN` | 非管理员 |

#### REVIEW-02 管理端创建审核记录

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/sport-records/{id}/reviews` |
| 鉴权 | ADMIN |
| 用途 | 审核记录，写入审核流水并流转状态（原 `PUT /admin/records/{id}/audit`） |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 运动记录 id |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验/映射 |
| --- | --- | --- | --- | --- |
| `decision` | string | 是 | `APPROVE` 通过、`INVALIDATE` 判定无效 | 仅接受两值；`APPROVE→action=1→afterStatus=1`，`INVALIDATE→action=2→afterStatus=3` |
| `reason` | string | 否 | 审核原因/备注 | 非空时写入记录 `remark` 与审核流水 `reason` |

**成功响应 `201 Created`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 审核流水 id |
| `recordId` | long | 被审核记录 id |
| `adminId` | long | 管理员 id |
| `decision` | string | `APPROVE` / `INVALIDATE` |
| `action` | int | 兼容字段：1 / 2 |
| `beforeStatus` | int | 审核前状态 |
| `afterStatus` | int | 审核后状态 1 / 3 |
| `reason` | string | 审核原因，可为 null |
| `createTime` | string | ISO-8601 |

```json
{
  "id": 301,
  "recordId": 9001,
  "adminId": 1,
  "decision": "INVALIDATE",
  "action": 2,
  "beforeStatus": 2,
  "afterStatus": 3,
  "reason": "轨迹与设备数据不一致",
  "createTime": "2026-11-24T11:00:00"
}
```

**业务说明**：`APPROVE` 只把状态改回 1，不补发积分；`INVALIDATE` 置 3 并发送失效事件，由积分服务生成负数调整流水扣回积分。

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `decision` 缺失 |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `NOT_FOUND` | 运动记录不存在 |
| 422 | `INVALID_REVIEW_DECISION` | `decision` 非 `APPROVE` / `INVALIDATE` |

### 4.5 积分

#### POINTS-01 查询每日积分汇总

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/points/daily-summary` |
| 鉴权 | 登录 |
| 用途 | 指定日期的积分汇总；取代原 `/points/today` |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `date` | string | 否 | `yyyy-MM-dd`；缺省为服务器当天（等价原 `today`） |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `date` | string | 汇总日期 |
| `totalPoints` | int | 当日合计 |
| `items` | array\<PointsTypeStat\> | 固定 3 条 |

```json
{
  "date": "2026-11-24",
  "totalPoints": 21,
  "items": [
    { "type": 1, "typeName": "运动积分", "points": 10, "maxPoints": 100 },
    { "type": 2, "typeName": "签到", "points": 11, "maxPoints": 0 },
    { "type": 4, "typeName": "调整", "points": 0, "maxPoints": 0 }
  ]
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `date` 不是合法 `yyyy-MM-dd` |
| 401 | `UNAUTHENTICATED` | 未登录 |

#### POINTS-02 分页查询积分流水

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/points/transactions` |
| 鉴权 | 登录 |
| 用途 | 本人积分流水分页 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`bizDate`，默认 `createTime,desc` |
| `type` | int | 否 | 1 运动、2 签到、3 连续奖励、4 调整；为空不限 |
| `from` | string | 否 | 业务日期下界 `yyyy-MM-dd` |
| `to` | string | 否 | 业务日期上界 `yyyy-MM-dd` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<PointsTransaction\> | 见 §3.3.8 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 5001,
      "pointsType": 1,
      "pointsTypeName": "运动积分",
      "points": 10,
      "bizDate": "2026-11-24",
      "remark": "运动积分",
      "createTime": "2026-11-24 07:35:01"
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `type` 非枚举值、日期格式非法 |
| 401 | `UNAUTHENTICATED` | 未登录 |

### 4.6 签到

#### CHECKIN-01 今日签到

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/check-ins` |
| 鉴权 | 登录 |
| 用途 | 创建今日签到 |

**Body**：无。

**成功响应 `201 Created`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `signDays` | int | 连续签到天数（含当天） |
| `signPoints` | int | 基础分，固定 1 |
| `rewardPoints` | int | 连续奖励 |
| `totalPoints` | int | 本次合计 |

```json
{
  "signDays": 7,
  "signPoints": 1,
  "rewardPoints": 10,
  "totalPoints": 11
}
```

**业务规则**：基础分 1；连续第 7/14/28 天分别奖励 10/20/40，其余 0。

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 409 | `CHECK_IN_DUPLICATE` | 今日已签到 |

#### CHECKIN-02 查询签到日历

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/check-ins` |
| 鉴权 | 登录 |
| 用途 | 按月查询签到日历 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `month` | string | 否 | `yyyy-MM`；缺省当前月 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `month` | string | 查询月份 |
| `signedDays` | array\<int\> | 已签到日期，1 起升序 |
| `continuousDays` | int | 截至该月连续天数 |

```json
{
  "month": "2026-11",
  "signedDays": [1, 2, 3, 4, 5, 6, 7, 24],
  "continuousDays": 7
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `month` 不是合法 `yyyy-MM`（原实现走 500，本次修正为 400） |
| 401 | `UNAUTHENTICATED` | 未登录 |

### 4.7 赛季与榜单

#### SEASON-01 查询赛季列表

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/seasons` |
| 鉴权 | 公开 |
| 用途 | 前台切换榜单赛季 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `status` | int | 否 | 0 未开始、1 进行中、2 已结束；缺省全部 |
| `sort` | string | 否 | 白名单：`id`、`beginDate`，默认 `id,desc` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<Season\> | 见 §3.3.10；公开接口不返回 `createTime`/`updateTime` |

```json
[
  {
    "id": 3,
    "name": "2026年11月赛季",
    "beginDate": "2026-11-01",
    "endDate": "2026-11-30",
    "status": 1
  }
]
```

**主要错误**：无业务错误。

#### SEASON-02 查询赛季榜单

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/seasons/{seasonId}/leaderboard` |
| 鉴权 | 公开（可选登录） |
| 用途 | 赛季总榜分页；登录时附带我的排名 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `seasonId` | string | 是 | 赛季 id；也接受字面量 `current` 表示当前赛季（保留原「缺省取当前赛季」语义） |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`rank`、`points`，默认 `rank,asc` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<LeaderboardEntry\> | 见 §3.3.11 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |
| `season` | object | `{id,name}` |
| `me` | object | `{myRank,myPoints}`；未登录为 null；未上榜 `myRank=0` |

```json
{
  "items": [
    {
      "rank": 1,
      "userId": 1008,
      "nickname": "夜跑达人",
      "avatar": "https://cdn.example.com/avatar/1008.png",
      "points": 420
    }
  ],
  "page": 0,
  "size": 10,
  "total": 128,
  "totalPages": 13,
  "season": { "id": 3, "name": "2026年11月赛季" },
  "me": { "myRank": 12, "myPoints": 86 }
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `SEASON_NOT_FOUND` | `seasonId` 不存在 |
| 401 | `UNAUTHENTICATED` | 携带了无效 Bearer（匿名放行时不校验） |

#### SEASON-03 查询我在赛季中的排名

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/seasons/{seasonId}/leaderboard/me` |
| 鉴权 | 公开（可选登录） |
| 用途 | 只返回我的名次与积分 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `seasonId` | string | 是 | 赛季 id，支持 `current` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `seasonId` | int | 赛季 id |
| `seasonName` | string | 赛季名称 |
| `myRank` | int | 名次，1 起；未上榜 0 |
| `myPoints` | int | 我的赛季积分 |

```json
{
  "seasonId": 3,
  "seasonName": "2026年11月赛季",
  "myRank": 12,
  "myPoints": 86
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `SEASON_NOT_FOUND` | 赛季不存在 |

#### SEASON-04 管理端查询全部赛季

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/admin/seasons` |
| 鉴权 | ADMIN |
| 用途 | 赛季配置页 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `status` | int | 否 | 赛季状态过滤 |
| `sort` | string | 否 | 白名单：`id`、`beginDate`，默认 `id,desc` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<Season\> | 见 §3.3.10，含 `createTime`/`updateTime` |

```json
[
  {
    "id": 3,
    "name": "2026年11月赛季",
    "beginDate": "2026-11-01",
    "endDate": "2026-11-30",
    "status": 1,
    "createTime": "2026-11-01T00:00:00",
    "updateTime": "2026-11-01T00:00:00"
  }
]
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | 非管理员 |

#### SEASON-05 管理端创建赛季

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/seasons` |
| 鉴权 | ADMIN |
| 用途 | 新建赛季，初始状态固定为 1（进行中） |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `name` | string | 是 | 赛季名称，全表唯一 | `@NotBlank` |
| `beginDate` | string | 是 | `yyyy-MM-dd` | `@NotNull` |
| `endDate` | string | 是 | `yyyy-MM-dd` | `@NotNull`，不得早于 `beginDate` |

**成功响应 `201 Created`**（`Location: /api/v1/admin/seasons/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Season | 见 §3.3.10，`status=1` |

```json
{
  "id": 4,
  "name": "2026年12月赛季",
  "beginDate": "2026-12-01",
  "endDate": "2026-12-31",
  "status": 1,
  "createTime": "2026-11-24T12:00:00",
  "updateTime": "2026-11-24T12:00:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 参数校验失败 |
| 403 | `FORBIDDEN` | 非管理员 |
| 409 | `SEASON_NAME_CONFLICT` | 赛季名称已存在 |
| 422 | `SEASON_DATE_INVALID` | 结束日期早于开始日期 |

#### SEASON-06 管理端结束赛季

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/seasons/{id}/closure` |
| 鉴权 | ADMIN |
| 用途 | 把赛季置为已结束（状态 2），历史流水与榜单不变 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | int | 是 | 赛季 id |

**Body**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Season | 见 §3.3.10，`status=2` |

```json
{
  "id": 3,
  "name": "2026年11月赛季",
  "beginDate": "2026-11-01",
  "endDate": "2026-11-30",
  "status": 2,
  "createTime": "2026-11-01T00:00:00",
  "updateTime": "2026-12-01T00:00:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `SEASON_NOT_FOUND` | 赛季不存在 |

### 4.8 商品

#### PRODUCT-01 查询商品分类

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/product-categories` |
| 鉴权 | 公开 |
| 用途 | 前台分类筛选 |

**参数**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<ProductCategory\> | 仅 `status=1`，按 `sort` 升序，见 §3.3.12 |

```json
[
  {
    "id": 1,
    "name": "运动服饰",
    "sort": 1,
    "status": 1,
    "createTime": "2026-11-01T00:00:00",
    "updateTime": "2026-11-01T00:00:00"
  }
]
```

**主要错误**：无业务错误。

#### PRODUCT-02 分页查询上架商品

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/products` |
| 鉴权 | 公开 |
| 用途 | 前台商品列表，服务端强制只查 `status=1` |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`price`、`sold`，默认 `createTime,desc` |
| `categoryId` | long | 否 | 分类过滤 |
| `keyword` | string | 否 | 商品名模糊匹配 |

> 不接受 `status` 参数：前台固定只返回上架商品，与原实现一致。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<Product\> | 见 §3.3.12（不含 `images`/`detail`） |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 3001,
      "categoryId": 1,
      "categoryName": "运动服饰",
      "name": "速干跑步T恤",
      "subtitle": "轻薄透气",
      "price": 12900,
      "stock": 88,
      "sold": 12,
      "coverUrl": "https://cdn.example.com/p/3001.png",
      "status": 1
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `INVALID_SORT_FIELD` | `sort` 不在白名单 |

#### PRODUCT-03 查询商品详情

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/products/{id}` |
| 鉴权 | 公开 |
| 用途 | 商品详情 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 商品 id |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Product | 见 §3.3.12，含 `images`、`detail` |

```json
{
  "id": 3001,
  "categoryId": 1,
  "categoryName": "运动服饰",
  "name": "速干跑步T恤",
  "subtitle": "轻薄透气",
  "price": 12900,
  "stock": 88,
  "sold": 12,
  "coverUrl": "https://cdn.example.com/p/3001.png",
  "images": [
    "https://cdn.example.com/p/3001-1.png",
    "https://cdn.example.com/p/3001-2.png"
  ],
  "detail": "<p>速干面料，适合日常训练。</p>",
  "status": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `PRODUCT_NOT_FOUND` | 商品不存在或已下架 |

#### PRODUCT-04 管理端分页查询商品

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/admin/products` |
| 鉴权 | ADMIN |
| 用途 | 商品维护，含下架商品 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`price`、`stock`、`sold`，默认 `createTime,desc` |
| `categoryId` | long | 否 | 分类过滤 |
| `keyword` | string | 否 | 商品名模糊匹配 |
| `status` | int | 否 | 0 下架、1 上架；缺省查全部 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<Product\> | 见 §3.3.12 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 3001,
      "categoryId": 1,
      "categoryName": "运动服饰",
      "name": "速干跑步T恤",
      "subtitle": "轻薄透气",
      "price": 12900,
      "stock": 88,
      "sold": 12,
      "coverUrl": "https://cdn.example.com/p/3001.png",
      "status": 0
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | 非管理员 |

#### PRODUCT-05 管理端创建商品

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/products` |
| 鉴权 | ADMIN |
| 用途 | 新增商品，销量强制置 0 |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `categoryId` | long | 是 | 分类 id | `@NotNull` |
| `name` | string | 是 | 商品名 | `@NotBlank` |
| `subtitle` | string | 否 | 副标题 | — |
| `price` | int | 是 | 单价（分） | `@NotNull` |
| `stock` | int | 是 | 库存 | `@NotNull` |
| `coverUrl` | string | 否 | 封面 | — |
| `images` | array\<string\> | 否 | 轮播图，落库 JSON | — |
| `detail` | string | 否 | 图文详情 | — |
| `status` | int | 否 | 0 下架、1 上架，默认 1 | — |

**成功响应 `201 Created`**（`Location: /api/v1/products/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Product | 见 §3.3.12，`sold=0` |

```json
{
  "id": 3002,
  "categoryId": 1,
  "categoryName": "运动服饰",
  "name": "轻量训练短裤",
  "subtitle": "速干弹力",
  "price": 9900,
  "stock": 120,
  "sold": 0,
  "coverUrl": "https://cdn.example.com/p/3002.png",
  "images": ["https://cdn.example.com/p/3002-1.png"],
  "detail": "<p>轻量速干。</p>",
  "status": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 参数校验失败 |
| 403 | `FORBIDDEN` | 非管理员 |
| 422 | `CATEGORY_NOT_FOUND` | 分类不存在 |

#### PRODUCT-06 管理端修改商品

| 项 | 值 |
| --- | --- |
| 方法 | `PATCH` |
| 路径 | `/api/v1/admin/products/{id}` |
| 鉴权 | ADMIN |
| 用途 | 运营修正商品信息（库存按表单值直接覆盖） |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 商品 id |

**Body**：字段同 PRODUCT-05，均可选；未传保持原值。`sold` 不可通过本接口修改。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `categoryId` | long | 否 | 分类 id |
| `name` | string | 否 | 商品名 |
| `subtitle` | string | 否 | 副标题 |
| `price` | int | 否 | 单价（分） |
| `stock` | int | 否 | 库存 |
| `coverUrl` | string | 否 | 封面 |
| `images` | array\<string\> | 否 | 轮播图 |
| `detail` | string | 否 | 图文详情 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Product | 见 §3.3.12 |

```json
{
  "id": 3001,
  "categoryId": 1,
  "categoryName": "运动服饰",
  "name": "速干跑步T恤（新款）",
  "subtitle": "轻薄透气升级版",
  "price": 13900,
  "stock": 100,
  "sold": 12,
  "coverUrl": "https://cdn.example.com/p/3001.png",
  "images": ["https://cdn.example.com/p/3001-1.png"],
  "detail": "<p>升级速干面料。</p>",
  "status": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 参数校验失败 |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `PRODUCT_NOT_FOUND` | 商品不存在 |
| 422 | `CATEGORY_NOT_FOUND` | 分类不存在 |

#### PRODUCT-07 管理端修改商品上下架状态

| 项 | 值 |
| --- | --- |
| 方法 | `PATCH` |
| 路径 | `/api/v1/admin/products/{id}/status` |
| 鉴权 | ADMIN |
| 用途 | 上架/下架（原 `status` 通过 Query 传递，改为 Body） |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 商品 id |

**Body**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `status` | int | 是 | 0 下架、1 上架 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 商品 id |
| `status` | int | 修改后的状态 |

```json
{
  "id": 3001,
  "status": 0
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `status` 缺失或非 0/1 |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `PRODUCT_NOT_FOUND` | 商品不存在 |

### 4.9 优惠券

#### COUPON-01 查询可领取优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/coupons/available` |
| 鉴权 | 登录 |
| 用途 | 领券中心；只返回发放中且在发放窗口内的券 |

**参数**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[]` | array\<Coupon\> | 见 §3.3.13；`status=3`；`received`/`available` 按当前用户计算 |

```json
[
  {
    "id": 7001,
    "name": "满 100 减 10",
    "discountType": 4,
    "discountValue": 1000,
    "thresholdAmount": 10000,
    "maxDiscountAmount": 0,
    "termDays": 30,
    "issueBeginTime": "2026-11-01 00:00:00",
    "issueEndTime": "2026-11-30 23:59:59",
    "totalNum": 1000,
    "issueNum": 236,
    "userLimit": 1,
    "status": 3,
    "received": false,
    "available": true
  }
]
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |

#### COUPON-02 领取优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/coupons/{couponId}/claims` |
| 鉴权 | 登录 |
| 用途 | 创建一条用户券（原 `/user-coupons/{couponId}/receive`） |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `couponId` | long | 是 | 券模板 id |

**请求头**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `Idempotency-Key` | 否 | 可选；缺省由服务端生成 `user_coupon.request_id` 兜底 |

**Body**：无。

**成功响应 `201 Created`**（`Location: /api/v1/users/me/coupons/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | UserCoupon | 见 §3.3.13；`id` 即旧 `userCouponId`，`status=1` |

```json
{
  "id": 8001,
  "couponId": 7001,
  "name": "满 100 减 10",
  "discountType": 4,
  "discountValue": 1000,
  "thresholdAmount": 10000,
  "maxDiscountAmount": 0,
  "termBeginTime": "2026-11-24 10:00:00",
  "termEndTime": "2026-12-24 10:00:00",
  "status": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `COUPON_NOT_FOUND` | 券模板不存在或未发放（`status≠3`） |
| 409 | `COUPON_UNAVAILABLE` | 未开始发放或发放已结束 |
| 409 | `COUPON_SOLD_OUT` | 已领完 |
| 409 | `USER_LIMIT_EXCEEDED` | 超出每人限领 |
| 429 | `RATE_LIMITED` | 同一用户同一券 5 秒内重复领取（Redis 短锁） |

#### COUPON-03 分页查询我的优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/users/me/coupons` |
| 鉴权 | 登录 |
| 用途 | 我的券列表；取代 `/user-coupons/page` |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`termEndTime`，默认 `createTime,desc` |
| `status` | int | 否 | 1 未使用、2 已使用、3 已过期；为空不限 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<UserCoupon\> | 见 §3.3.13 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 8001,
      "couponId": 7001,
      "name": "满 100 减 10",
      "discountType": 4,
      "discountValue": 1000,
      "thresholdAmount": 10000,
      "maxDiscountAmount": 0,
      "termBeginTime": "2026-11-24 10:00:00",
      "termEndTime": "2026-12-24 10:00:00",
      "status": 1
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |

#### COUPON-04 管理端分页查询优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/admin/coupons` |
| 鉴权 | ADMIN |
| 用途 | 券模板维护，不过滤状态 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`issueBeginTime`，默认 `createTime,desc` |
| `status` | int | 否 | 券模板状态过滤，缺省全部 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<Coupon\> | 见 §3.3.13；`received`/`available` 为 null |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 7001,
      "name": "满 100 减 10",
      "discountType": 4,
      "discountValue": 1000,
      "thresholdAmount": 10000,
      "maxDiscountAmount": 0,
      "termDays": 30,
      "issueBeginTime": "2026-11-01 00:00:00",
      "issueEndTime": "2026-11-30 23:59:59",
      "totalNum": 1000,
      "issueNum": 236,
      "userLimit": 1,
      "status": 3,
      "received": null,
      "available": null
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | 非管理员 |

#### COUPON-05 管理端创建优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/coupons` |
| 鉴权 | ADMIN |
| 用途 | 创建券模板；`issueNum`、`usedNum` 置 0 |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验/默认 |
| --- | --- | --- | --- | --- |
| `name` | string | 是 | 券名 | `@NotBlank` |
| `discountType` | int | 是 | 1 每满减、2 折扣、3 无门槛立减、4 满减 | `@NotNull` |
| `discountValue` | int | 是 | 优惠值（分；折扣为折扣率） | `@NotNull` |
| `thresholdAmount` | int | 否 | 门槛（分），默认 0 | — |
| `maxDiscountAmount` | int | 否 | 最高优惠（分），0 不限，默认 0 | — |
| `totalNum` | int | 是 | 发放总量 | `@NotNull` |
| `userLimit` | int | 是 | 每人限领 | `@NotNull` |
| `issueBeginTime` | string | 否 | 发放开始 `yyyy-MM-dd HH:mm:ss` | — |
| `issueEndTime` | string | 否 | 发放结束 | — |
| `termDays` | int | 否 | 领取后有效天数，默认 30 | — |
| `termBeginTime` | string | 否 | 固定有效期开始 | — |
| `termEndTime` | string | 否 | 固定有效期结束 | — |
| `status` | int | 否 | 初始状态，默认 3（发放中） | — |

**成功响应 `201 Created`**（`Location: /api/v1/admin/coupons/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Coupon | 见 §3.3.13，`issueNum=0` |

```json
{
  "id": 7002,
  "name": "满 200 减 30",
  "discountType": 4,
  "discountValue": 3000,
  "thresholdAmount": 20000,
  "maxDiscountAmount": 0,
  "termDays": 30,
  "issueBeginTime": "2026-12-01 00:00:00",
  "issueEndTime": "2026-12-31 23:59:59",
  "totalNum": 500,
  "issueNum": 0,
  "userLimit": 1,
  "status": 3,
  "received": null,
  "available": null
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 参数校验失败 |
| 403 | `FORBIDDEN` | 非管理员 |

#### COUPON-06 管理端开始发放优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/coupons/{id}/publication` |
| 鉴权 | ADMIN |
| 用途 | 状态置为 3（发放中）；`issueBeginTime` 为空时补当前时间 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 券模板 id |

**Body**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Coupon | 见 §3.3.13，`status=3` |

```json
{
  "id": 7001,
  "name": "满 100 减 10",
  "discountType": 4,
  "discountValue": 1000,
  "thresholdAmount": 10000,
  "maxDiscountAmount": 0,
  "termDays": 30,
  "issueBeginTime": "2026-11-01 00:00:00",
  "issueEndTime": "2026-11-30 23:59:59",
  "totalNum": 1000,
  "issueNum": 236,
  "userLimit": 1,
  "status": 3,
  "received": null,
  "available": null
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `COUPON_NOT_FOUND` | 券模板不存在 |

#### COUPON-07 管理端暂停发放优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/admin/coupons/{id}/suspension` |
| 鉴权 | ADMIN |
| 用途 | 状态置为 5（暂停）；已领取的券仍可使用 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 券模板 id |

**Body**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Coupon | 见 §3.3.13，`status=5` |

```json
{
  "id": 7001,
  "name": "满 100 减 10",
  "discountType": 4,
  "discountValue": 1000,
  "thresholdAmount": 10000,
  "maxDiscountAmount": 0,
  "termDays": 30,
  "issueBeginTime": "2026-11-01 00:00:00",
  "issueEndTime": "2026-11-30 23:59:59",
  "totalNum": 1000,
  "issueNum": 236,
  "userLimit": 1,
  "status": 5,
  "received": null,
  "available": null
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 403 | `FORBIDDEN` | 非管理员 |
| 404 | `COUPON_NOT_FOUND` | 券模板不存在 |

### 4.10 订单

#### ORDER-01 创建订单

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/orders` |
| 鉴权 | 登录 |
| 用途 | 下单：校验商品与券、试算优惠、原子扣库存、写订单 |

**请求头**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `Idempotency-Key` | 条件必填 | 与 Body 的 `requestId` 二选一；都缺失返回 `422` |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验/约束 |
| --- | --- | --- | --- | --- |
| `productId` | long | 是 | 商品 id | `@NotNull`，必须存在且上架 |
| `quantity` | int | 是 | 数量 | `@NotNull`、`@Min(1)`，默认 1 |
| `userCouponId` | long | 否 | 用户券 id（即 UserCoupon.id） | 属于本人、未使用、在有效期内 |
| `requestId` | string | 条件必填 | 客户端下单请求号；未传 `Idempotency-Key` 时必填 | 同一用户下幂等 |

**成功响应 `201 Created`**（`Location: /api/v1/orders/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Order | 见 §3.3.14，新订单 `status=0` |

```json
{
  "id": 11001,
  "orderNo": "YD17639496000001234",
  "totalAmount": 12900,
  "discountAmount": 1000,
  "payAmount": 11900,
  "status": 0,
  "createTime": "2026-11-24 10:00:00",
  "payTime": null,
  "items": [
    {
      "productId": 3001,
      "productName": "速干跑步T恤",
      "productCover": "https://cdn.example.com/p/3001.png",
      "price": 12900,
      "quantity": 1,
      "discountAmount": 1000,
      "realAmount": 11900
    }
  ]
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `requestId` 为空、数量小于 1 等 |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `PRODUCT_NOT_FOUND` | 商品不存在或已下架 |
| 404 | `COUPON_NOT_FOUND` | 使用的券模板不存在 |
| 409 | `STOCK_INSUFFICIENT` | 库存不足 |
| 409 | `COUPON_UNAVAILABLE` | 券不可用/已过期/未达门槛 |
| 422 | `IDEMPOTENCY_KEY_REQUIRED` | `Idempotency-Key` 与 `requestId` 都缺失 |

#### ORDER-02 分页查询我的订单

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/orders` |
| 鉴权 | 登录 |
| 用途 | 我的订单列表 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 否 | 从 0 开始，默认 0 |
| `size` | int | 否 | 默认 10，最大 100 |
| `sort` | string | 否 | 白名单：`createTime`、`payTime`，默认 `createTime,desc` |
| `status` | int | 否 | 订单状态过滤 |
| `from` | string | 否 | 下单时间下界 `yyyy-MM-dd HH:mm:ss` |
| `to` | string | 否 | 下单时间上界 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<Order\> | 见 §3.3.14 |
| `page` / `size` / `total` / `totalPages` | — | 标准分页字段 |

```json
{
  "items": [
    {
      "id": 11001,
      "orderNo": "YD17639496000001234",
      "totalAmount": 12900,
      "discountAmount": 1000,
      "payAmount": 11900,
      "status": 0,
      "createTime": "2026-11-24 10:00:00",
      "payTime": null,
      "items": [
        {
          "productId": 3001,
          "productName": "速干跑步T恤",
          "productCover": "https://cdn.example.com/p/3001.png",
          "price": 12900,
          "quantity": 1,
          "discountAmount": 1000,
          "realAmount": 11900
        }
      ]
    }
  ],
  "page": 0,
  "size": 10,
  "total": 1,
  "totalPages": 1
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |

#### ORDER-03 查询订单详情

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/orders/{id}` |
| 鉴权 | 登录 |
| 用途 | 订单详情；非本人按不存在处理 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 订单 id |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | Order | 见 §3.3.14 |

```json
{
  "id": 11001,
  "orderNo": "YD17639496000001234",
  "totalAmount": 12900,
  "discountAmount": 1000,
  "payAmount": 11900,
  "status": 1,
  "createTime": "2026-11-24 10:00:00",
  "payTime": "2026-11-24 10:02:00",
  "items": [
    {
      "productId": 3001,
      "productName": "速干跑步T恤",
      "productCover": "https://cdn.example.com/p/3001.png",
      "price": 12900,
      "quantity": 1,
      "discountAmount": 1000,
      "realAmount": 11900
    }
  ]
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `NOT_FOUND` | 订单不存在或非本人 |

#### ORDER-04 创建订单支付

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/orders/{id}/payments` |
| 鉴权 | 登录 |
| 用途 | 模拟支付：把待支付订单置为已支付；已支付重复调用幂等返回 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 订单 id |

**请求头**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `Idempotency-Key` | 否 | 可选；重复支付本身已幂等 |

**Body**：无（不接第三方支付）。

**成功响应 `201 Created`**（`Location: /api/v1/orders/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `orderId` | long | 订单 id |
| `orderNo` | string | 订单号 |
| `payAmount` | int | 实付金额（分） |
| `status` | string | 固定 `PAID` |
| `payTime` | string | 支付时间 |

```json
{
  "orderId": 11001,
  "orderNo": "YD17639496000001234",
  "payAmount": 11900,
  "status": "PAID",
  "payTime": "2026-11-24 10:02:00"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `NOT_FOUND` | 订单不存在或非本人 |
| 409 | `ORDER_STATE_CONFLICT` | 订单状态非 0 且非 1（不允许支付） |

#### ORDER-05 创建订单取消

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/orders/{id}/cancellations` |
| 鉴权 | 登录 |
| 用途 | 取消待支付订单；回补库存与销量、退回用户券 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 订单 id |

**Body**：无。

**成功响应 `201 Created`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `orderId` | long | 订单 id |
| `status` | int | 固定 2（已取消） |

```json
{
  "orderId": 11001,
  "status": 2
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 未登录 |
| 404 | `NOT_FOUND` | 订单不存在或非本人 |
| 409 | `ORDER_STATE_CONFLICT` | 订单状态非 0 且非 2（不允许取消） |

### 4.11 Agent

**统一约定**

- 前缀 `/api/v1/agent`，经网关访问，`Authorization: Bearer <JWT>` 必填；用户身份取网关注入的 `X-User-Id`。
- 对话类接口把上游 `Authorization` 透传给 MCP 工具。
- 集合响应为 `{items, limit}`（游标/上限式，见 §2.5）；失败体同样是 `{error:{code,message},traceId}`，不再使用 FastAPI 的 `{"detail":...}`。
- 资源字段统一 camelCase；当前 Memory Service 部分接口返回 snake_case（如 `memory_key`），落地时由 Agent 层统一转换。例外：SSE 的 `usage` 计数键沿用上游 `prompt_tokens` / `completion_tokens` / `total_tokens`，避免评测口径变化。

#### AGENT-01 健康检查

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/agent/health` |
| 鉴权 | 登录（经网关） |
| 用途 | 探测 Agent 与 Memory Service 连通性 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `status` | string | `UP` / `DEGRADED` |
| `model` | string | 模型名 |
| `llm_configured` | boolean | 是否配置 LLM Key |
| `memory` | string | `UP` / `DOWN` |

```json
{
  "status": "UP",
  "model": "deepseek-chat",
  "llm_configured": true,
  "memory": "UP"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 经网关缺少 Bearer（网关未放行 `/agent/**`） |

> Memory Service 不可用时 `status=DEGRADED`、`memory=DOWN`，仍返回 200。

#### AGENT-02 创建会话

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/agent/conversations` |
| 鉴权 | 登录 |
| 用途 | 新建空会话，前端先拿 id 再发消息 |

**Body**：无。

**成功响应 `201 Created`**（`Location: /api/v1/agent/conversations/{id}`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | AgentConversation | 见 §3.3.16 |

```json
{
  "id": "c_9f2a7d4b8e4f",
  "title": "新会话",
  "status": "active",
  "messageCount": 0,
  "lastMessageAt": null,
  "createdAt": "2026-11-24T10:00:00Z"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 401 | `UNAUTHENTICATED` | 缺少 Bearer 或 `X-User-Id` |

#### AGENT-03 查询会话列表

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/agent/conversations` |
| 鉴权 | 登录 |
| 用途 | 按最近活跃倒序列出未删除会话 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `limit` | int | 否 | 1~100，默认 50 |
| `sort` | string | 否 | 仅 `lastMessageAt`，默认 `lastMessageAt,desc` |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<AgentConversation\> | 见 §3.3.16 |
| `limit` | int | 实际生效上限 |

```json
{
  "items": [
    {
      "id": "c_9f2a7d4b8e4f",
      "title": "马拉松训练计划",
      "status": "active",
      "messageCount": 12,
      "lastMessageAt": "2026-11-24T09:30:00Z",
      "createdAt": "2026-11-20T08:00:00Z"
    }
  ],
  "limit": 50
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `limit` 不在 1~100 |
| 401 | `UNAUTHENTICATED` | 未认证 |

#### AGENT-04 修改会话标题

| 项 | 值 |
| --- | --- |
| 方法 | `PATCH` |
| 路径 | `/api/v1/agent/conversations/{id}` |
| 鉴权 | 登录 |
| 用途 | 重命名会话 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 会话 id |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `title` | string | 是 | 新标题 | 1~100 字符 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | AgentConversation | 见 §3.3.16 |

```json
{
  "id": "c_9f2a7d4b8e4f",
  "title": "周末半马训练",
  "status": "active",
  "messageCount": 12,
  "lastMessageAt": "2026-11-24T09:30:00Z",
  "createdAt": "2026-11-20T08:00:00Z"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | 标题长度不在 1~100 |
| 404 | `NOT_FOUND` | 会话不存在或不属于当前用户 |

#### AGENT-05 删除会话

| 项 | 值 |
| --- | --- |
| 方法 | `DELETE` |
| 路径 | `/api/v1/agent/conversations/{id}` |
| 鉴权 | 登录 |
| 用途 | 软删除会话；归档成功后清理正文，长期记忆保留 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 会话 id |

**成功响应 `204 No Content`**：无 body。

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `NOT_FOUND` | 会话不存在或不属于当前用户 |

#### AGENT-06 查询会话消息

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/agent/conversations/{id}/messages` |
| 鉴权 | 登录 |
| 用途 | 按 `seq` 向前翻页拉取消息 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 会话 id |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `beforeSeq` | int | 否 | `>=1`；对应旧 `before_seq` |
| `limit` | int | 否 | 1~200，默认 50 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `conversation` | AgentConversation | 见 §3.3.16 |
| `items` | array\<AgentMessage\> | 按 `seq` 升序 |
| `limit` | int | 实际生效上限 |

```json
{
  "conversation": {
    "id": "c_9f2a7d4b8e4f",
    "title": "马拉松训练计划",
    "status": "active",
    "messageCount": 12,
    "lastMessageAt": "2026-11-24T09:30:00Z",
    "createdAt": "2026-11-20T08:00:00Z"
  },
  "items": [
    {
      "id": "m_001",
      "seq": 1,
      "role": "user",
      "content": "帮我制定半马训练计划",
      "status": "completed",
      "steps": [],
      "createdAt": "2026-11-20T08:01:00Z"
    },
    {
      "id": "m_002",
      "seq": 2,
      "role": "assistant",
      "content": "建议每周 4 次训练……",
      "status": "completed",
      "steps": [{ "tool": "training_plan", "arguments": { "weeks": 8 } }],
      "createdAt": "2026-11-20T08:01:05Z"
    }
  ],
  "limit": 50
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `beforeSeq<1` 或 `limit` 越界 |
| 404 | `NOT_FOUND` | 会话不存在或不属于当前用户 |

#### AGENT-07 发送消息（流式 / 非流式）

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/agent/conversations/{id}/messages` |
| 鉴权 | 登录 + Bearer 透传 |
| 用途 | 向会话发送用户消息；由 `Accept` 协商返回 SSE 或完整 JSON |
| 覆盖旧接口 | `POST /agent/chat/stream` 与 `POST /agent/chat` |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 会话 id。旧接口允许 `conversation_id` 为空自动建会话，现改为先调 AGENT-02 |

**请求头**

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `Accept` | 是 | `text/event-stream` 走 SSE；`application/json` 走非流式 |
| `Idempotency-Key` | 否 | 对应旧 `client_message_id`，最长 36 |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `message` | string | 是 | 用户消息 | 1~2000 |
| `clientMessageId` | string | 否 | 兼容旧字段，等价 `Idempotency-Key` | 最长 36 |

**成功响应（`Accept: text/event-stream`，`200 OK`）**

响应头：`Content-Type: text/event-stream`、`Cache-Control: no-cache`、`Connection: keep-alive`、`X-Accel-Buffering: no`。

事件顺序：`start` → 一个或多个 `delta` / `tool` → `done` 或 `error`。

| 事件 | data 字段 | 说明 |
| --- | --- | --- |
| `start` | `model`、`tools` | 开始 |
| `delta` | `content` | 增量文本 |
| `tool` | `tool`、`arguments` | 工具调用 |
| `done` | `answer`、`steps`、`usage`、`conversationId`、`userMessageId`、`assistantMessageId` | 结束 |
| `error` | `message`、`code`（可选） | 流内错误 |

```
event: start
data: {"model":"deepseek-chat","tools":3}

event: delta
data: {"content":"建议"}

event: done
data: {"answer":"建议每周 4 次训练……","steps":[],"usage":{"prompt_tokens":0,"completion_tokens":0,"total_tokens":0},"conversationId":"c_9f2a7d4b8e4f","userMessageId":"m_003","assistantMessageId":"m_004"}
```

**成功响应（`Accept: application/json`，`200 OK`）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `answer` | string | 完整回答 |
| `steps` | array | 工具步骤 |
| `route` | string | 路由到的专家 |
| `expertStatuses` | array | 各专家执行状态 |
| `usage` | object | token 统计 |
| `conversationId` | string | 会话 id（旧 snake_case `conversation_id` 转为 camelCase） |
| `userMessageId` | string | 用户消息 id |
| `assistantMessageId` | string | 助手消息 id |

```json
{
  "answer": "建议每周 4 次训练……",
  "steps": [],
  "route": "training",
  "expertStatuses": [{ "expert": "training", "status": "completed" }],
  "usage": { "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0 },
  "conversationId": "c_9f2a7d4b8e4f",
  "userMessageId": "m_003",
  "assistantMessageId": "m_004"
}
```

**主要错误**（前置校验发生在开始流之前，因此以普通 HTTP 返回）

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `message` 为空或超长 |
| 401 | `UNAUTHENTICATED` | 缺少 Bearer / `X-User-Id` |
| 404 | `NOT_FOUND` | 会话不存在 |
| 409 | `CONVERSATION_BUSY` | 会话正在生成回复 |
| 409 | `DUPLICATE_MESSAGE` | 会话内重复消息 |
| 409 | `LEASE_LOST` | 生成租约失效 |
| 503 | `DEPENDENCY_UNAVAILABLE` | Memory Service / LLM / MCP 不可用 |
| 500 | `INTERNAL_ERROR` | 非流式接口的未知异常 |

#### AGENT-08 查询长期记忆

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/agent/memories` |
| 鉴权 | 登录 |
| 用途 | 列出 active 状态长期记忆，按更新时间倒序 |

**Query**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `limit` | int | 否 | 1~200，默认 100 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array\<AgentMemory\> | 见 §3.3.16 |
| `limit` | int | 实际生效上限 |

```json
{
  "items": [
    {
      "id": 41,
      "type": "preference",
      "key": "preferred_sport",
      "canonicalKey": "preferred_sport",
      "canonicalSource": "explicit",
      "value": "跑步",
      "confidence": 0.92,
      "validFrom": "2026-11-20T08:00:00Z",
      "expiresAt": null,
      "lastAccessedAt": "2026-11-24T09:30:00Z",
      "accessCount": 5,
      "sourceConversationId": "c_9f2a7d4b8e4f"
    }
  ],
  "limit": 100
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `limit` 不在 1~200 |
| 401 | `UNAUTHENTICATED` | 未认证 |

#### AGENT-09 删除长期记忆

| 项 | 值 |
| --- | --- |
| 方法 | `DELETE` |
| 路径 | `/api/v1/agent/memories/{id}` |
| 鉴权 | 登录 |
| 用途 | 软删除一条记忆（置 deleted，保留历史版本） |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 记忆 id |

**成功响应 `204 No Content`**：无 body。

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `NOT_FOUND` | 记忆不存在或不属于当前用户 |

#### AGENT-10 召回待遗忘记忆候选

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/agent/memory-forget-candidates` |
| 鉴权 | 登录 |
| 用途 | 按自然语言描述召回候选，仅预览不删除（原 `/agent/memories/forget-preview`） |

**Body**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `query` | string | 是 | 自然语言描述 | 1~500 |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `candidates` | array | 候选记忆 |
| `candidates[].id` | long | 记忆 id |
| `candidates[].memoryKey` | string | 记忆 key（上游 `memory_key` 转 camelCase） |
| `candidates[].canonicalKey` | string | 归一化 key |
| `candidates[].memoryType` | string | 记忆类型 |
| `candidates[].value` | string | 内容 |
| `candidates[].confidence` | number | 置信度 |
| `candidates[].score` | number | 匹配得分 |
| `candidates[].strategy` | string | 匹配策略 |
| `autoDeleteMemoryId` | long | 可自动删除的唯一候选；无则 null |
| `strategy` | string | 整体策略 |

```json
{
  "candidates": [
    {
      "id": 41,
      "memoryKey": "preferred_sport",
      "canonicalKey": "preferred_sport",
      "memoryType": "preference",
      "value": "跑步",
      "confidence": 0.92,
      "score": 0.88,
      "strategy": "exact"
    }
  ],
  "autoDeleteMemoryId": 41,
  "strategy": "exact"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 400 | `VALIDATION_FAILED` | `query` 为空或超长 |
| 401 | `UNAUTHENTICATED` | 未认证 |

#### AGENT-11 创建会话归档

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/agent/conversations/{id}/archives` |
| 鉴权 | 登录 |
| 用途 | 手动触发归档，返回 `jobId` 供轮询 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 会话 id |

**Body**：无。

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `jobId` | string | 异步任务 id |
| `status` | string | 固定 `PENDING` |

```json
{
  "jobId": "job_20261124_0001",
  "status": "PENDING"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `NOT_FOUND` | 会话不存在或不属于当前用户 |
| 503 | `DEPENDENCY_UNAVAILABLE` | Memory Service 不可用 |

#### AGENT-12 查询最新会话归档

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 路径 | `/api/v1/agent/conversations/{id}/archives` |
| 鉴权 | 登录 |
| 用途 | 返回最新归档快照元数据，不返回归档文件内容 |

**Path 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 会话 id |

**成功响应 `200 OK`**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| 资源 | AgentArchive | 见 §3.3.16 |

```json
{
  "id": 7,
  "conversationId": "c_9f2a7d4b8e4f",
  "snapshotVersion": 1,
  "objectKey": "agent/archive/c_9f2a7d4b8e4f/v1.jsonl.zst",
  "manifestKey": "agent/archive/c_9f2a7d4b8e4f/v1.manifest.json",
  "format": "jsonl.zst",
  "schemaVersion": "1.0",
  "messageFromSeq": 1,
  "messageToSeq": 120,
  "messageCount": 120,
  "sizeBytes": 524288,
  "checksumSha256": "9f1c2a7d4b8e4f61",
  "status": "COMPLETED",
  "archivedAt": "2026-11-24T09:40:00Z",
  "expiresAt": "2026-12-24T09:40:00Z"
}
```

**主要错误**

| HTTP | code | 触发条件 |
| --- | --- | --- |
| 404 | `NOT_FOUND` | 会话不存在、无归档记录或不属于当前用户 |
| 503 | `DEPENDENCY_UNAVAILABLE` | Memory Service 不可用 |

---

## 5. 旧 → 新映射表

### 5.1 Spring 业务接口（44 条）

| 旧编号 | 旧方法 | 旧路径 | 新编号 | 新方法 | 新路径 | 变化说明 |
| --- | --- | --- | --- | --- | --- | --- |
| U-01 | POST | `/api/auth/login` | AUTH-01 | POST | `/api/v1/auth/sessions` | 登录改为创建会话资源；成功码 200→201；响应体去 `{code,msg,data}` |
| U-02 | POST | `/api/auth/register` | AUTH-03 | POST | `/api/v1/users` | 注册归入用户集合；成功码 200→201 |
| U-03 | GET | `/api/user/me` | AUTH-04 | GET | `/api/v1/users/me` | 路径归入 `users` 资源 |
| U-04 | GET | `/internal/users` | AUTH-05 | GET | `/internal/v1/users` | 增加版本段；保留裸数组契约 |
| S-01 | GET | `/api/sport/types` | SPORT-01 | GET | `/api/v1/sport-types` | 复数 kebab-case 资源 |
| S-02 | GET | `/api/sport/rules` | SPORT-02 | GET | `/api/v1/points-rules` | 规则独立为一级资源 |
| S-03 | POST | `/api/sport/records` | RECORD-01 | POST | `/api/v1/sport-records` | 复数路径；幂等键改请求头；返回完整资源（原仅 id） |
| S-04 | GET | `/api/sport/records/page` | RECORD-02 | GET | `/api/v1/sport-records` | 去掉 `/page`；`pageNo/pageSize`→`page/size`；`beginTime/endTime`→`from/to`；分页字段重命名 |
| S-05 | GET | `/api/sport/records/{id}` | RECORD-03 | GET | `/api/v1/sport-records/{id}` | 仅路径变更 |
| S-06 | DELETE | `/api/sport/records/{id}` | RECORD-04 | POST | `/api/v1/sport-records/{id}/appeals` | DELETE 不再表示申诉；改为创建申诉子资源；返回 201 |
| S-07 | GET | `/api/admin/sport/rules` | SPORT-03 | GET | `/api/v1/admin/points-rules` | 规则资源化；新增可选过滤/排序 |
| S-08 | POST | `/api/admin/sport/rules` | SPORT-04 | POST | `/api/v1/admin/points-rules` | 成功码 200→201；返回创建的规则资源 |
| S-09 | PUT | `/api/admin/sport/rules/{id}` | SPORT-05 | PATCH | `/api/v1/admin/points-rules/{id}` | `PUT` 全量→`PATCH` 局部；返回更新后资源 |
| S-10 | GET | `/api/admin/records/page` | REVIEW-01 | GET | `/api/v1/admin/sport-records` | 去掉 `/page`；资源名复数化；分页字段重命名 |
| S-11 | PUT | `/api/admin/records/{id}/audit` | REVIEW-02 | POST | `/api/v1/admin/sport-records/{id}/reviews` | 审核动作改为创建审核记录；body `action(1/2)`→`decision(APPROVE/INVALIDATE)`；返回审核流水 |
| P-01 | GET | `/api/points/today` | POINTS-01 | GET | `/api/v1/points/daily-summary` | 资源化命名；支持 `date`；响应新增 `date` 字段 |
| P-02 | GET | `/api/points/records/page` | POINTS-02 | GET | `/api/v1/points/transactions` | `/records/page`→`/transactions`；分页字段重命名 |
| P-03 | POST | `/api/sign-records` | CHECKIN-01 | POST | `/api/v1/check-ins` | 签到资源化；成功码 200→201 |
| P-04 | GET | `/api/sign-records` | CHECKIN-02 | GET | `/api/v1/check-ins` | 签到资源化；`month` 非法由 500 修正为 400 |
| P-05 | GET | `/api/boards/total` | SEASON-02 | GET | `/api/v1/seasons/{seasonId}/leaderboard` | 榜单挂到赛季下；`seasonId` 由 Query 改为 Path（支持 `current`）；响应追加 `season`/`me`，`myRank/myPoints` 保留 |
| P-06 | GET | `/api/boards/total/my-rank` | SEASON-03 | GET | `/api/v1/seasons/{seasonId}/leaderboard/me` | 我的排名成为榜单子资源；字段名 `myRank/myPoints` 不变 |
| P-07 | GET | `/api/boards/seasons` | SEASON-01 | GET | `/api/v1/seasons` | 赛季升级为一级资源 |
| P-08 | GET | `/api/admin/seasons` | SEASON-04 | GET | `/api/v1/admin/seasons` | 仅命名空间变更；新增可选过滤/排序 |
| P-09 | POST | `/api/admin/seasons` | SEASON-05 | POST | `/api/v1/admin/seasons` | 成功码 200→201；返回创建的赛季资源 |
| P-10 | PUT | `/api/admin/seasons/{id}/close` | SEASON-06 | POST | `/api/v1/admin/seasons/{id}/closure` | 动作名词化；`PUT`→`POST`；返回结束后的赛季资源 |
| M-01 | GET | `/api/products/categories` | PRODUCT-01 | GET | `/api/v1/product-categories` | 分类独立为一级资源 |
| M-02 | GET | `/api/products/page` | PRODUCT-02 | GET | `/api/v1/products` | 去掉 `/page`；分页字段重命名；不再接受 `status` |
| M-03 | GET | `/api/products/{id}` | PRODUCT-03 | GET | `/api/v1/products/{id}` | 仅路径变更 |
| M-04 | GET | `/api/admin/products/page` | PRODUCT-04 | GET | `/api/v1/admin/products` | 去掉 `/page`；分页字段重命名 |
| M-05 | POST | `/api/admin/products` | PRODUCT-05 | POST | `/api/v1/admin/products` | 成功码 200→201；返回创建的商品资源 |
| M-06 | PUT | `/api/admin/products/{id}` | PRODUCT-06 | PATCH | `/api/v1/admin/products/{id}` | `PUT` 全量→`PATCH` 局部；返回更新后资源 |
| M-07 | PUT | `/api/admin/products/{id}/status` | PRODUCT-07 | PATCH | `/api/v1/admin/products/{id}/status` | 方法改 `PATCH`；`status` 由 Query 改为 Body |
| M-08 | GET | `/api/user-coupons/available` | COUPON-01 | GET | `/api/v1/coupons/available` | 券模板资源化（`user-coupons`→`coupons`） |
| M-09 | POST | `/api/user-coupons/{couponId}/receive` | COUPON-02 | POST | `/api/v1/coupons/{couponId}/claims` | 领取改为 claims 子资源；返回 UserCoupon（`userCouponId`→`id`） |
| M-10 | GET | `/api/user-coupons/page` | COUPON-03 | GET | `/api/v1/users/me/coupons` | 我的券挂到 `users/me`；分页字段重命名 |
| M-11 | GET | `/api/admin/coupons/list` | COUPON-04 | GET | `/api/v1/admin/coupons` | 去掉 `/list`；由全量数组改为分页 |
| M-12 | POST | `/api/admin/coupons` | COUPON-05 | POST | `/api/v1/admin/coupons` | 成功码 200→201；返回创建的券模板 |
| M-13 | PUT | `/api/admin/coupons/{id}/issue` | COUPON-06 | POST | `/api/v1/admin/coupons/{id}/publication` | 动作名词化；返回更新后的券模板 |
| M-14 | PUT | `/api/admin/coupons/{id}/pause` | COUPON-07 | POST | `/api/v1/admin/coupons/{id}/suspension` | 动作名词化；返回更新后的券模板 |
| M-15 | POST | `/api/orders` | ORDER-01 | POST | `/api/v1/orders` | 幂等键改请求头；成功码 200→201 |
| M-16 | POST | `/api/orders/{orderId}/pay` | ORDER-04 | POST | `/api/v1/orders/{id}/payments` | 支付改为 payments 子资源；返回支付视图（原返回 OrderVO） |
| M-17 | POST | `/api/orders/{orderId}/cancel` | ORDER-05 | POST | `/api/v1/orders/{id}/cancellations` | 取消改为 cancellations 子资源；返回取消视图 |
| M-18 | GET | `/api/orders/page` | ORDER-02 | GET | `/api/v1/orders` | 去掉 `/page`；分页字段重命名 |
| M-19 | GET | `/api/orders/{orderId}` | ORDER-03 | GET | `/api/v1/orders/{id}` | 仅路径变更 |

> 统计：4（认证与用户）+ 11（运动/规则/审核）+ 10（积分/签到/榜单/赛季）+ 19（商品/券/订单）= 44 条。

### 5.2 Agent 接口（13 条）

| 旧编号 | 旧方法 | 旧路径 | 新编号 | 新方法 | 新路径 | 变化说明 |
| --- | --- | --- | --- | --- | --- | --- |
| A-01 | GET | `/agent/health` | AGENT-01 | GET | `/api/v1/agent/health` | 统一版本前缀 |
| A-02 | GET | `/agent/conversations` | AGENT-03 | GET | `/api/v1/agent/conversations` | 响应 `{conversations}`→`{items,limit}` |
| A-03 | POST | `/agent/conversations` | AGENT-02 | POST | `/api/v1/agent/conversations` | 成功码 200→201 + `Location` |
| A-04 | GET | `/agent/conversations/{conversation_id}/messages` | AGENT-06 | GET | `/api/v1/agent/conversations/{id}/messages` | 参数 `before_seq`→`beforeSeq`；响应 `{items,limit}` |
| A-05 | PATCH | `/agent/conversations/{conversation_id}` | AGENT-04 | PATCH | `/api/v1/agent/conversations/{id}` | 路径参数名统一为 `{id}` |
| A-06 | DELETE | `/agent/conversations/{conversation_id}` | AGENT-05 | DELETE | `/api/v1/agent/conversations/{id}` | 成功后返回 204 而非 `{ok:true}` |
| A-07 | POST | `/agent/conversations/{conversation_id}/archive` | AGENT-11 | POST | `/api/v1/agent/conversations/{id}/archives` | `archive` 名词化为 `archives`；返回 `jobId`/`status` |
| A-08 | GET | `/agent/conversations/{conversation_id}/archive` | AGENT-12 | GET | `/api/v1/agent/conversations/{id}/archives` | `archive` 名词化为 `archives` |
| A-09 | GET | `/agent/memories` | AGENT-08 | GET | `/api/v1/agent/memories` | 响应 `{memories}`→`{items,limit}`；字段 camelCase |
| A-10 | POST | `/agent/memories/forget-preview` | AGENT-10 | POST | `/api/v1/agent/memory-forget-candidates` | 路径改为名词资源；字段 camelCase |
| A-11 | DELETE | `/agent/memories/{memory_id}` | AGENT-09 | DELETE | `/api/v1/agent/memories/{id}` | 成功后 204 |
| A-12 | POST | `/agent/chat/stream` | AGENT-07 | POST | `/api/v1/agent/conversations/{id}/messages` | 消息成为子资源；`Accept: text/event-stream` 走 SSE |
| A-13 | POST | `/agent/chat` | AGENT-07 | POST | `/api/v1/agent/conversations/{id}/messages` | 同一接口；`Accept: application/json` 走非流式 |

> 统计：13 条旧接口 → 12 个新接口（A-12/A-13 合并为 AGENT-07，按 `Accept` 协商）。

---

## 6. 落地建议

### 6.1 网关路由

现有网关对 `/api/**` 使用 `StripPrefix=1`。新增 v1 路由需要 `StripPrefix=2`（`/api/v1/users/me` → `/users/me`），可与旧路由并存：

| 路由 id | Path 断言 | StripPrefix | 目标 |
| --- | --- | --- | --- |
| `user-v1` | `/api/v1/auth/**`、`/api/v1/users`（精确）、`/api/v1/users/me`（精确） | 2 | `lb://yuedong-user` |
| `sport-v1` | `/api/v1/sport-types/**`、`/api/v1/points-rules/**`、`/api/v1/sport-records/**`、`/api/v1/admin/points-rules/**`、`/api/v1/admin/sport-records/**` | 2 | `lb://yuedong-sport` |
| `points-v1` | `/api/v1/points/**`、`/api/v1/check-ins/**`、`/api/v1/seasons/**`、`/api/v1/admin/seasons/**` | 2 | `lb://yuedong-points` |
| `product-v1` | `/api/v1/products/**`、`/api/v1/product-categories/**`、`/api/v1/coupons/**`、`/api/v1/users/me/coupons/**`、`/api/v1/orders/**`、`/api/v1/admin/products/**`、`/api/v1/admin/coupons/**` | 2 | `lb://yuedong-product` |
| `agent-v1` | `/api/v1/agent/**` | 2 | `lb://agent`（下游仍是 `/agent/**`） |

同时需要：

1. **公开路径白名单**新增：`POST /api/v1/auth/sessions`、`POST /api/v1/users`、`GET /api/v1/sport-types`、`GET /api/v1/points-rules`、`GET /api/v1/product-categories`、`GET /api/v1/products/**`、`GET /api/v1/seasons/**`。
2. **限流规则**：`POST /api/v1/auth/sessions` 5 次/分钟/IP，其余 120 次/分钟/IP。
3. **`/internal/v1/**` 不配置网关路由**，保持仅内网可达。
4. 网关错误响应体改为 `{error:{code,message},traceId}`，401/403/429 同时设置 HTTP 状态码。

> **路由优先级提示**：`/api/v1/users/me/coupons` 属于商品服务，但前缀看起来属于用户服务。`user-v1` 必须只精确匹配 `/api/v1/users` 与 `/api/v1/users/me`（不要写成 `/api/v1/users/**`），否则会把它错误转发到 `yuedong-user`。若保留通配，需把 `product-v1` 的 `Path` 声明放在 `user-v1` 之前。

### 6.2 Controller 与 DTO 改造

- 每个资源一个 Controller，`@RequestMapping` 只写到资源复数根（如 `/sport-records`），子路径用 `@PostMapping("/{id}/appeals")`。
- 列表接口统一接收 `page`/`size`/`sort` 的查询对象（推荐 `PageableQuery`，`page` 从 0 直传 MyBatis-Plus `Page` 时 +1，保持 SQL 不变）。
- 新增 `@PatchMapping` 处理局部更新；未传字段为 `null` 时不更新，避免全量覆盖。
- 幂等：在网关或公共模块加 `Idempotency-Key` 拦截器，按 `(userId, method, path, key)` 存 Redis；命中直接回放首次响应。
- 统一异常处理：`BizException` 携带 `httpStatus + errorCode`，`GlobalExceptionHandler` 输出 `{error,traceId}`；`@Valid` 失败映射 400，业务语义失败映射 422。
- 统一分页返回：`PageDTO` 改为 `{items,page,size,total,totalPages}`，或在 VO 层转换，不改 Mapper。
- Agent 侧新增 `/agent/conversations/{id}/messages` 路由，内部复用 `chat_events` / `run_chat`，按 `Accept` 选择 `StreamingResponse` 或 JSON；把 snake_case 字段统一转 camelCase。

### 6.3 前端 `api.js` 调整

- `request.js` 的 `baseURL` 由 `/api` 改为 `/api/v1`；响应拦截器不再判断 `code===200`，直接返回 `response.data`。
- 错误处理改为读取 `error.response.data.error.message` 与 `error.response.data.traceId`；401 仍清理 token。
- `api.js` 路径替换（按 §5.1）：`/auth/login`→`/auth/sessions`、`/sport/records/page`→`/sport-records`、`/boards/total`→`/seasons/{seasonId}/leaderboard`、`/user-coupons/page`→`/users/me/coupons`、`/orders/page`→`/orders`、`/admin/records/page`→`/admin/sport-records` 等。
- 创建类调用统一生成幂等键：

```js
const withIdempotency = (config = {}) => ({
  ...config,
  headers: { ...(config.headers || {}), 'Idempotency-Key': crypto.randomUUID() }
})
export const createSportRecord = (data) => request.post('/sport-records', data, withIdempotency())
export const createOrder = (data) => request.post('/orders', data, withIdempotency())
```

- SSE：浏览器 `EventSource` 不能设置 `Authorization`，改用 `fetch` + `ReadableStream` 读取 `text/event-stream`，并在请求头带 `Accept: text/event-stream`、`Authorization`、`Idempotency-Key`。
- 分页参数从 `pageNo/pageSize` 改为 `page/size`，页码减 1；列表取值从 `data.list` 改为 `body.items`。

### 6.4 兼容期双路径

| 阶段 | 网关 | 响应体 | 说明 |
| --- | --- | --- | --- |
| 阶段 0 | 仅 `/api/**` | `{code,msg,data}` | 现状 |
| 阶段 1 | 同时挂 `/api/**` 与 `/api/v1/**` | 新路径新响应；旧路径旧响应 | 前端按页面逐步切流，后端不改旧接口 |
| 阶段 2 | 旧路径加响应适配 | 旧路径仍返回 `{code,msg,data}`，内部转调 v1 | 用 `ModifyResponseBody` 或 BFF 包装：`{code:200,msg:"OK",data:<v1 body>}` |
| 阶段 3 | 仅 `/api/v1/**` | 新响应 | 旧路径下线，观察期 ≥2 周且 404 归零 |

- 旧路径保持 HTTP 200 + 业务 code 的行为，直到下线，避免旧客户端中断。
- 新路径不回写旧响应形状，两种契约不在同一路径混用。
- 灰度：按 `api.js` 调用点逐个切换，不做全局一刀切。

### 6.5 破坏性变化清单

| # | 变化 | 影响 | 处理 |
| --- | --- | --- | --- |
| 1 | 响应体去掉 `{code,msg,data}` 包装 | 所有前端解包逻辑 | 升级 `request.js`；兼容期用适配层 |
| 2 | 分页 `pageNo/pageSize`→`page/size`，`{total,pages,list}`→`{items,page,size,total,totalPages}` | 所有列表页 | 前端同步改字段；页码减 1 |
| 3 | 业务错误不再 HTTP 200，改用 4xx/5xx + `{error,traceId}` | 错误提示与重试 | 拦截器改读 `error` |
| 4 | `DELETE /sport-records/{id}` 不再表示申诉 | 运动记录删除/申诉按钮 | 改调 `POST /sport-records/{id}/appeals` |
| 5 | 审核 `action=1/2`→`decision=APPROVE/INVALIDATE` | 管理端审核页 | 同步字段；响应可选 `action` 兼容 |
| 6 | 创建类接口返回完整资源而非 `id`/`null` | 下单后跳转、提交记录取 id | 改取 `body.id`；兼容期可同时返回 `data.id` |
| 7 | 领券响应 `userCouponId`→`id` | 我的券/下单选择券 | 同步字段；`userCouponId` 仍作为下单入参名保留 |
| 8 | 管理端券列表由数组改为分页 | 券管理页 | 补 `page/size` 与 `items` |
| 9 | Agent 会话需先创建再发消息；`Accept` 协商 | 聊天页 | 先 `POST /conversations`；SSE 用 fetch |
| 10 | Agent 字段 camelCase 化 | 聊天/记忆页 | 同步字段名 |

### 6.6 迁移顺序

1. **基础设施（1 周）**：网关 v1 路由 + 公开白名单 + 限流；统一异常体；`Idempotency-Key` 拦截器；分页 DTO 改造。
2. **只读公开接口（1 周）**：`sport-types`、`points-rules`、`product-categories`、`products`、`seasons`、`leaderboard`、`leaderboard/me`。风险最低，可先验证网关与响应体。
3. **认证与用户（1 周）**：`auth/sessions`、`users`、`users/me`；前端登录态切换；登出（设计新增）可后置。
4. **运动与积分（1.5 周）**：`sport-records`（含 appeals）、`admin/sport-records`（含 reviews）、`points/*`、`check-ins`。
5. **商品、券、订单（1.5 周）**：`products` 管理端、`coupons`、`users/me/coupons`、`orders`（payments/cancellations）。
6. **Agent（1 周）**：前缀与字段统一，新增消息路由与 `Accept` 协商；前端聊天页切 fetch SSE。
7. **清理（0.5 周）**：旧路由下线、适配层移除、监控确认无旧路径流量。

每完成一步都保留旧路径可回滚；灰度期间以路径维度监控 4xx/5xx 与 P95 延迟。

---

## 7. 实现状态

> 状态定义：
> - **对应现有实现**：业务逻辑已存在，仅路径/方法变化，Controller 改注解即可。
> - **仅语义调整**：复用现有 Service，但需改 Controller/DTO/VO、响应体、状态码或资源视图。
> - **需新增**：当前无对应实现，需要新增业务逻辑。

### 7.1 认证与用户

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| AUTH-01 | `POST /api/v1/auth/sessions` | 仅语义调整 | 复用 `AuthController.login`，改路径与 201 |
| AUTH-02 | `DELETE /api/v1/auth/sessions/current` | **需新增** | 设计新增，当前无登出接口 |
| AUTH-03 | `POST /api/v1/users` | 仅语义调整 | 复用 `register`，改路径与 201 |
| AUTH-04 | `GET /api/v1/users/me` | 对应现有实现 | 复用 `UserController.me` |
| AUTH-05 | `GET /internal/v1/users` | 对应现有实现 | 复用 `InternalUserController`，加版本段 |

### 7.2 运动类型与积分规则

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| SPORT-01 | `GET /api/v1/sport-types` | 对应现有实现 | 复用 `SportController.types` |
| SPORT-02 | `GET /api/v1/points-rules` | 对应现有实现 | 复用 `SportController.rules` |
| SPORT-03 | `GET /api/v1/admin/points-rules` | 对应现有实现 | 复用 `AdminSportController.rules`，可选过滤 |
| SPORT-04 | `POST /api/v1/admin/points-rules` | 仅语义调整 | `saveRule` 返回 void，需返回创建资源 |
| SPORT-05 | `PATCH /api/v1/admin/points-rules/{id}` | 仅语义调整 | `updateRule` 改 PATCH 并返回资源 |

### 7.3 运动记录

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| RECORD-01 | `POST /api/v1/sport-records` | 仅语义调整 | 复用 `createRecord`；幂等键入 Header；返回完整 VO |
| RECORD-02 | `GET /api/v1/sport-records` | 仅语义调整 | 分页参数与字段重命名 |
| RECORD-03 | `GET /api/v1/sport-records/{id}` | 对应现有实现 | 复用 `detail` |
| RECORD-04 | `POST /api/v1/sport-records/{id}/appeals` | 仅语义调整 | 复用 `deleteMyRecord`（实为置审核中），改动作语义 |

### 7.4 管理端审核

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| REVIEW-01 | `GET /api/v1/admin/sport-records` | 对应现有实现 | 复用 `pageAdminRecords`，路径变化 |
| REVIEW-02 | `POST /api/v1/admin/sport-records/{id}/reviews` | 仅语义调整 | 复用 `audit`；`action`→`decision`；返回审核流水 |

### 7.5 积分

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| POINTS-01 | `GET /api/v1/points/daily-summary` | 仅语义调整 | 复用 `queryToday`，加 `date` 入参/出参 |
| POINTS-02 | `GET /api/v1/points/transactions` | 仅语义调整 | 复用 `queryPage`，路径与分页字段变化 |

### 7.6 签到

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| CHECKIN-01 | `POST /api/v1/check-ins` | 仅语义调整 | 复用 `SignService.sign`，路径与 201 |
| CHECKIN-02 | `GET /api/v1/check-ins` | 仅语义调整 | 复用 `SignService.query`，路径；非法月份改 400 |

### 7.7 赛季与榜单

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| SEASON-01 | `GET /api/v1/seasons` | 对应现有实现 | 复用 `BoardController.seasons` |
| SEASON-02 | `GET /api/v1/seasons/{seasonId}/leaderboard` | 仅语义调整 | 复用 `BoardService.query`，改造响应组合 |
| SEASON-03 | `GET /api/v1/seasons/{seasonId}/leaderboard/me` | 仅语义调整 | 复用 `BoardService.myRank`，路径参数化 |
| SEASON-04 | `GET /api/v1/admin/seasons` | 对应现有实现 | 复用 `AdminSeasonController.list` |
| SEASON-05 | `POST /api/v1/admin/seasons` | 仅语义调整 | `createSeason` 返回 void，需返回资源 |
| SEASON-06 | `POST /api/v1/admin/seasons/{id}/closure` | 仅语义调整 | 复用 `closeSeason`，`PUT`→`POST`，返回资源 |

### 7.8 商品

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| PRODUCT-01 | `GET /api/v1/product-categories` | 对应现有实现 | 复用 `ProductController.categories` |
| PRODUCT-02 | `GET /api/v1/products` | 仅语义调整 | 复用 `pageProducts`，分页字段重命名 |
| PRODUCT-03 | `GET /api/v1/products/{id}` | 对应现有实现 | 复用 `detail` |
| PRODUCT-04 | `GET /api/v1/admin/products` | 仅语义调整 | 复用管理端分页，路径变化 |
| PRODUCT-05 | `POST /api/v1/admin/products` | 仅语义调整 | `save` 返回 void，需返回商品资源 |
| PRODUCT-06 | `PATCH /api/v1/admin/products/{id}` | 仅语义调整 | `update` 改 PATCH 并返回资源 |
| PRODUCT-07 | `PATCH /api/v1/admin/products/{id}/status` | 仅语义调整 | `status` 由 Query 改 Body；返回结果 |

### 7.9 优惠券

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| COUPON-01 | `GET /api/v1/coupons/available` | 对应现有实现 | 复用 `CouponService.available` |
| COUPON-02 | `POST /api/v1/coupons/{couponId}/claims` | 仅语义调整 | 复用 `receive`，返回 UserCoupon |
| COUPON-03 | `GET /api/v1/users/me/coupons` | 仅语义调整 | 复用 `myCoupons`，路径与分页字段变化 |
| COUPON-04 | `GET /api/v1/admin/coupons` | 仅语义调整 | 原返回全量数组，需补分页查询 |
| COUPON-05 | `POST /api/v1/admin/coupons` | 仅语义调整 | `save` 返回 void，需返回券模板 |
| COUPON-06 | `POST /api/v1/admin/coupons/{id}/publication` | 仅语义调整 | 复用 `issue`，`PUT`→`POST`，返回资源 |
| COUPON-07 | `POST /api/v1/admin/coupons/{id}/suspension` | 仅语义调整 | 复用 `pause`，`PUT`→`POST`，返回资源 |

### 7.10 订单

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| ORDER-01 | `POST /api/v1/orders` | 仅语义调整 | 复用 `create`；幂等键入 Header；201 |
| ORDER-02 | `GET /api/v1/orders` | 仅语义调整 | 复用 `page`，分页字段重命名 |
| ORDER-03 | `GET /api/v1/orders/{id}` | 对应现有实现 | 复用 `detail` |
| ORDER-04 | `POST /api/v1/orders/{id}/payments` | 仅语义调整 | 复用 `pay`，返回支付视图 |
| ORDER-05 | `POST /api/v1/orders/{id}/cancellations` | 仅语义调整 | 复用 `cancel`，返回取消视图 |

### 7.11 Agent

| 新编号 | 接口 | 状态 | 说明 |
| --- | --- | --- | --- |
| AGENT-01 | `GET /api/v1/agent/health` | 仅语义调整 | 复用 `/agent/health`，加版本前缀 |
| AGENT-02 | `POST /api/v1/agent/conversations` | 仅语义调整 | 复用创建会话，201 + `Location` |
| AGENT-03 | `GET /api/v1/agent/conversations` | 仅语义调整 | 响应 `{conversations}`→`{items,limit}` |
| AGENT-04 | `PATCH /api/v1/agent/conversations/{id}` | 对应现有实现 | 复用重命名 |
| AGENT-05 | `DELETE /api/v1/agent/conversations/{id}` | 对应现有实现 | 复用软删除，返回 204 |
| AGENT-06 | `GET /api/v1/agent/conversations/{id}/messages` | 仅语义调整 | `before_seq`→`beforeSeq`，响应 `{items,limit}` |
| AGENT-07 | `POST /api/v1/agent/conversations/{id}/messages` | 仅语义调整 | 合并 `chat/stream` 与 `chat`；新增路由 + `Accept` 协商；字段 camelCase |
| AGENT-08 | `GET /api/v1/agent/memories` | 仅语义调整 | 响应 `{memories}`→`{items,limit}`，camelCase |
| AGENT-09 | `DELETE /api/v1/agent/memories/{id}` | 对应现有实现 | 复用删除记忆，204 |
| AGENT-10 | `POST /api/v1/agent/memory-forget-candidates` | 仅语义调整 | 复用 forget-preview，路径名词化 + camelCase |
| AGENT-11 | `POST /api/v1/agent/conversations/{id}/archives` | 仅语义调整 | 复用归档触发，`archive`→`archives` |
| AGENT-12 | `GET /api/v1/agent/conversations/{id}/archives` | 仅语义调整 | 复用归档查询，`archive`→`archives` |

### 7.12 自查清单

| 检查项 | 结果 |
| --- | --- |
| 旧 Spring 接口 44 条全部出现在 §5.1 | 是（U-01~04、S-01~11、P-01~10、M-01~19） |
| 旧 Agent 接口 13 条全部出现在 §5.2 | 是（A-01~A-13） |
| 新接口总数与分组一致 | 57 = 5+5+4+2+2+2+6+7+7+5+12 |
| 路径无动词 | 是（`sessions`、`appeals`、`reviews`、`payments`、`cancellations`、`claims`、`publication`、`suspension`、`closure`、`archives`、`memory-forget-candidates` 均为名词） |
| 分页约定前后一致 | Spring 域统一 `{items,page,size,total,totalPages}`；Agent 例外已在 §2.5/§4.11 显式声明 |
| 错误体与状态码前后一致 | 统一 `{error:{code,message,details},traceId}`，映射表见 §2.7 |
| 幂等字段映射完整 | `Idempotency-Key` ↔ `clientRecordNo` / `requestId` / `client_message_id`，见 §2.9 |
| 未编造业务能力 | 登出已标注「设计新增」；申诉/支付/审核为现有能力的名词化子资源，无新增业务分支 |
