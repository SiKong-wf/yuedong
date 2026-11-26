# 悦动运动打卡平台 API 接口文档

| 项目 | 内容 |
| --- | --- |
| 项目名称 | 悦动运动打卡与积分平台（yuedong） |
| 文档版本 | v1.0.0（对应父工程 `com.yuedong:yuedong:1.0.0`，Agent 服务 `0.2.0`） |
| 生成日期 | 2026-11-24 |
| 文档范围 | Spring Cloud Gateway 统一入口及其后的 user / sport / points / product 四个业务服务，附 Python Agent 对外接口 |
| 接口数量 | Spring 业务接口 44 个（含 1 个内部接口）；Agent 对外接口 13 个（附录） |
| 文档说明 | 本文档基于仓库当前源码逐文件核对生成，路径、方法、字段名、校验注解与状态枚举均以源码为准；如与旧文档冲突，以本文档和源码为准。 |

> **⚠️ 状态说明（2026-11-25 核对）**：本文档**运动域**章节已失效。
> 其中的 `/api/sport/types`、`/api/sport/rules`、`/api/admin/sport/rules`、`/api/admin/records/{id}/audit`，
> 以及 `SportType`、`SportPointsRule`、`SportRecord.status`、`sportType/distance/rawPoints` 等结构，
> 都属于运动模块简化前的接口，当前代码中不存在。
> 运动域现状见 [code-wiki/06](../code-wiki/06-运动服务-sport.md)，积分与签到现状见 [code-wiki/07](../code-wiki/07-积分服务-points.md)。
> 其余域未逐节复核。

---

## 阅读指南

1. 所有对外请求统一从网关 `http://127.0.0.1:8080` 进入，文档中的「对外路径」均以 `/api` 开头（Agent 以 `/agent` 开头）。
2. 网关配置了 `StripPrefix=1`，会去掉第一段 `/api` 后再转发给下游服务，因此「下游路径」通常不带 `/api`；阅读源码时请以 Controller 的 `@RequestMapping` 为准。
3. 鉴权列含义：
   - **公开**：无需 `Authorization` 头，网关直接放行。
   - **登录**：必须携带 `Authorization: Bearer <JWT>`，网关校验后注入 `X-User-Id`。
   - **ADMIN**：在「登录」基础上，JWT 中的 `role` 必须为 `ADMIN`。
   - **内部**：仅供服务间调用，不经过网关，使用 `X-Internal-Token` 校验。
4. 统一响应中的 `code` 是业务状态码，不一定等于 HTTP 状态码；业务服务内部异常通常仍返回 HTTP 200，由前端读取 `code` 判断成败。
5. 分页接口统一使用 `pageNo` / `pageSize`，返回统一分页结构，详见 §1.4。
6. 金额字段统一单位为「分」，距离统一为「米」，时长统一为「秒」。

---

## 目录

- [1. 通用约定](#1-通用约定)
  - [1.1 服务与 Base URL](#11-服务与-base-url)
  - [1.2 鉴权方式](#12-鉴权方式)
  - [1.3 统一响应](#13-统一响应)
  - [1.4 分页参数与分页响应](#14-分页参数与分页响应)
  - [1.5 网关限流](#15-网关限流)
  - [1.6 公共数据模型](#16-公共数据模型)
  - [1.7 错误码表](#17-错误码表)
- [2. 认证与用户](#2-认证与用户)
- [3. 运动](#3-运动)
- [4. 积分、签到、榜单与赛季](#4-积分签到榜单与赛季)
- [5. 商品、优惠券与订单](#5-商品优惠券与订单)
- [6. Agent 对外接口附录](#6-agent-对外接口附录)
- [7. 状态与枚举](#7-状态与枚举)
- [8. 重要业务说明](#8-重要业务说明)
- [9. 已知差异](#9-已知差异)

---

## 1. 通用约定

### 1.1 服务与 Base URL

| 服务 | 端口 | 网关路由前缀 | 说明 |
| --- | --- | --- | --- |
| 网关 `yuedong-gateway` | 8080 | `/api/**` | 统一入口，JWT 鉴权、限流、跨域 |
| 用户服务 `yuedong-user` | 8081 | `/api/auth/**`、`/api/user/**` | 登录注册、用户资料、内部批量查询 |
| 运动服务 `yuedong-sport` | 8082 | `/api/sport/**`、`/api/admin/sport/**`、`/api/admin/records/**` | 运动类型、积分规则、运动记录、审核 |
| 积分服务 `yuedong-points` | 8083 | `/api/points/**`、`/api/sign-records/**`、`/api/boards/**`、`/api/admin/seasons/**` | 积分流水、签到、榜单、赛季 |
| 商品服务 `yuedong-product` | 8084 | `/api/products/**`、`/api/user-coupons/**`、`/api/orders/**`、`/api/admin/products/**`、`/api/admin/coupons/**` | 商品、优惠券、订单 |
| Agent 服务 | 8090 | `/agent/**` | Python FastAPI，网关直连且不做 `StripPrefix` |

- **对外 Base URL**：`http://127.0.0.1:8080`
- 网关不启用服务名自动路由（`spring.cloud.gateway.discovery.locator.enabled=false`），只暴露上方显式路由。
- `/internal/**` 未配置网关路由，外部无法通过网关访问。

### 1.2 鉴权方式

#### 1.2.1 用户身份（Bearer JWT）

```
Authorization: Bearer <token>
```

网关 `JwtAuthFilter` 处理流程：

1. 公开路径直接放行；非公开路径缺少 `Authorization: Bearer` 时返回 HTTP 401。
2. 解析 JWT（签名、有效期）失败返回 HTTP 401，响应体为 `{"code":401,"msg":"登录状态已失效","data":null}`。
3. 路径以 `/api/admin/` 开头时要求 JWT 中 `role=ADMIN`，否则返回 HTTP 403，响应体为 `{"code":403,"msg":"无管理员权限","data":null}`。
4. 校验通过后，先删除客户端可能伪造的 `X-User-Id`、`X-Username`、`X-User-Role` 请求头，再按 JWT 内容重新写入：
   - `X-User-Id`：用户 id（JWT `sub`）
   - `X-Username`：用户名
   - `X-User-Role`：角色（`USER` / `ADMIN`）

下游业务服务只信任网关注入的 `X-User-Id`，不接受请求参数中的 `userId`，以避免越权。

#### 1.2.2 网关公开路径

以下请求无需登录（`JwtAuthFilter#isPublic`）：

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/auth/login` | 登录 |
| `POST /api/auth/register` | 注册 |
| `GET /actuator/health`（前缀匹配） | 健康检查 |
| `GET /api/sport/types` | 运动类型 |
| `GET /api/sport/rules` | 积分规则 |
| `GET /api/products/**` | 商品分类、商品分页、商品详情 |
| `GET /api/boards/**` | 榜单与赛季列表 |

> 说明：公开路径如果携带了格式错误的 Bearer token，网关仍会进入校验逻辑并返回 401；不携带 `Authorization` 头时才会匿名放行。

#### 1.2.3 服务间内部调用

内部接口使用共享令牌：

```
X-Internal-Token: <yuedong.internal.token 配置值>
```

用户服务的内部接口 `GET /internal/users` 会校验该令牌；未配置或与请求头不一致时抛出 `403` 业务异常。

#### 1.2.4 角色

| 角色 | 说明 |
| --- | --- |
| `USER` | 普通用户，自助注册默认角色 |
| `ADMIN` | 管理员，仅能由后台/数据库分配；所有 `/api/admin/**` 接口要求该角色 |

### 1.3 统一响应

业务服务统一返回 `R<T>`：

```json
{
  "code": 200,
  "msg": "OK",
  "data": {}
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `code` | int | 业务状态码，`200` 表示成功；其余见 §1.7 |
| `msg` | string | 提示信息，成功固定为 `OK` |
| `data` | T | 业务数据；失败或无需返回数据时为 `null` |

补充说明：

- `GlobalExceptionHandler` 只设置响应体，HTTP 状态码仍为 200；前端应以 `code` 为准。
- 网关自身产生的 401 / 403 / 429 会同时设置 HTTP 状态码和统一响应体。
- `@Valid` 校验失败返回 `code=400`，`msg` 为第一条字段错误信息。

### 1.4 分页参数与分页响应

分页查询参数基类 `PageQuery`：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `pageNo` | int | 否 | 1 | 页码，从 1 开始；小于 1 按 1 处理 |
| `pageSize` | int | 否 | 10 | 每页条数；小于 1 按 10 处理，最大 100，超出截断为 100 |

分页响应 `PageDTO<T>`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `total` | long | 总记录数 |
| `pages` | long | 总页数 |
| `list` | array\<T\> | 当前页数据，无数据时为空数组 |

示例：

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 26,
    "pages": 3,
    "list": []
  }
}
```

### 1.5 网关限流

`RateLimitFilter` 基于 Redis 按客户端 IP 做固定窗口计数：

| 路径 | 限额 | 窗口 |
| --- | --- | --- |
| `POST /api/auth/login` | 5 次 | 1 分钟 |
| 其他接口（`/actuator` 除外） | 120 次 | 1 分钟 |

超限返回 HTTP 429：

```json
{"code":42900,"msg":"请求过于频繁，请稍后再试","data":null}
```

Redis 不可用时限流 fail-open（放行）。

### 1.6 公共数据模型

#### 1.6.1 UserVO

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 用户 id（雪花） |
| `username` | string | 登录名 |
| `nickname` | string | 昵称 |
| `avatar` | string | 头像地址，可为 null |
| `role` | string | `USER` / `ADMIN` |

#### 1.6.2 UserBriefDTO（内部接口）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 用户 id |
| `username` | string | 登录名 |
| `nickname` | string | 昵称 |
| `avatar` | string | 头像地址，可为 null |

#### 1.6.3 SportType（实体直接返回）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | int | 类型 id（种子数据指定，非自增） |
| `code` | string | 类型编码，唯一 |
| `name` | string | 类型名称 |
| `unit` | string | 默认计量单位，`KM` / `MIN` |
| `icon` | string | 图标 |
| `sort` | int | 排序值，升序 |
| `status` | int | 1 启用、0 停用 |
| `createTime` | string | 创建时间，实体默认 ISO-8601（如 `2026-11-01T00:00:00`） |
| `updateTime` | string | 更新时间，同上 |

#### 1.6.4 SportPointsRule（实体直接返回）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 规则 id |
| `sportType` | int | 运动类型 id，一种类型仅一条规则 |
| `unitValue` | int | 每多少个单位计一次分（如每 3km 的 3） |
| `unit` | string | 计量单位，`KM` / `MIN` |
| `pointsPerUnit` | int | 每单位积分 |
| `singleCap` | int | 单次积分上限，0 表示不限 |
| `dailyCap` | int | 每日积分上限，0 表示不限（由积分服务执行） |
| `status` | int | 1 启用、0 停用 |
| `remark` | string | 备注 |
| `createTime` | string | ISO-8601 |
| `updateTime` | string | ISO-8601 |

#### 1.6.5 SportRecordVO

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 记录 id |
| `userId` | long | 所属用户 id |
| `sportType` | int | 运动类型 id |
| `sportTypeName` | string | 运动类型名称 |
| `distance` | int | 距离（米），未填为 0 |
| `duration` | int | 时长（秒） |
| `calories` | int | 卡路里，未填为 0 |
| `points` | int | 按规则计算的原始积分 |
| `clientRecordNo` | string | 客户端幂等号 |
| `startTime` | string | 开始时间，`yyyy-MM-dd HH:mm:ss` |
| `endTime` | string | 结束时间，`yyyy-MM-dd HH:mm:ss` |
| `status` | int | 记录状态，见 §7 |
| `remark` | string | 备注/申诉原因 |
| `createTime` | string | 创建时间，`yyyy-MM-dd HH:mm:ss` |

#### 1.6.6 PointsTodayVO / PointsTypeStatVO

`PointsTodayVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `totalPoints` | int | 当日积分合计（含负数调整） |
| `items` | array\<PointsTypeStatVO\> | 分类型明细，固定 3 条（运动、签到、调整） |

`PointsTypeStatVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `type` | int | 积分类型码 |
| `typeName` | string | 类型中文名 |
| `points` | int | 当日该类型积分 |
| `maxPoints` | int | 日上限；仅运动类型有值（默认 100），其余为 0 表示不展示进度 |

#### 1.6.7 PointsRecordVO

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 流水 id |
| `pointsType` | int | 积分类型码，见 §7 |
| `pointsTypeName` | string | 类型中文名 |
| `points` | int | 积分变动值，负数为扣回 |
| `bizDate` | string | 业务日期，`yyyy-MM-dd` |
| `remark` | string | 备注 |
| `createTime` | string | 创建时间，`yyyy-MM-dd HH:mm:ss` |

#### 1.6.8 SignResultVO / SignRecordVO

`SignResultVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `signDays` | int | 连续签到天数（含当天） |
| `signPoints` | int | 基础签到分，固定 1 |
| `rewardPoints` | int | 连续签到阶梯奖励 |
| `totalPoints` | int | 本次合计（基础分 + 奖励） |

`SignRecordVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `month` | string | 查询月份，`yyyy-MM` |
| `signedDays` | array\<int\> | 已签到日期（1 起，升序） |
| `continuousDays` | int | 截至该月的连续签到天数；最近一次签到不在该月时为 0 |

#### 1.6.9 BoardVO / BoardItemVO / SeasonVO

`BoardVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `seasonId` | int | 赛季 id |
| `seasonName` | string | 赛季名称 |
| `myRank` | int | 我的名次，1 起；登录但未上榜为 0；未登录时部分接口返回 null |
| `myPoints` | int | 我的赛季积分；未登录时部分接口返回 null |
| `total` | long | 上榜人数 |
| `pages` | long | 总页数 |
| `list` | array\<BoardItemVO\> | 当前页榜单；仅 `/boards/total` 接口填充 |

`BoardItemVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rank` | int | 名次，1 起 |
| `userId` | long | 用户 id |
| `nickname` | string | 昵称；用户服务不可用时为 `用户{id}` |
| `avatar` | string | 头像，可为 null |
| `points` | int | 赛季累计积分 |

`SeasonVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | int | 赛季 id |
| `name` | string | 名称 |
| `beginDate` | string | 开始日期，`yyyy-MM-dd` |
| `endDate` | string | 结束日期，`yyyy-MM-dd` |
| `status` | int | 0 未开始、1 进行中、2 已结束 |

#### 1.6.10 Season（实体直接返回）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | int | 赛季 id |
| `name` | string | 名称，唯一 |
| `beginDate` | string | 开始日期，`yyyy-MM-dd` |
| `endDate` | string | 结束日期，`yyyy-MM-dd` |
| `status` | int | 0 未开始、1 进行中、2 已结束 |
| `createTime` | string | ISO-8601 |
| `updateTime` | string | ISO-8601 |

#### 1.6.11 ProductCategory（实体直接返回）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 分类 id（手工指定） |
| `name` | string | 分类名 |
| `sort` | int | 排序值，升序 |
| `status` | int | 0 停用、1 启用 |
| `createTime` | string | ISO-8601 |
| `updateTime` | string | ISO-8601 |

#### 1.6.12 ProductVO / ProductDetailVO

`ProductVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 商品 id |
| `categoryId` | long | 分类 id |
| `categoryName` | string | 分类名 |
| `name` | string | 商品名 |
| `subtitle` | string | 副标题 |
| `price` | int | 单价（分） |
| `stock` | int | 库存 |
| `sold` | int | 已售数量 |
| `coverUrl` | string | 封面图 |
| `status` | int | 0 下架、1 上架 |

`ProductDetailVO` 在 `ProductVO` 字段基础上增加：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `images` | array\<string\> | 轮播图地址数组 |
| `detail` | string | 图文详情 |

#### 1.6.13 CouponVO / UserCouponVO / CouponReceiveVO

`CouponVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 券模板 id |
| `name` | string | 券名 |
| `discountType` | int | 1 每满减、2 折扣、3 无门槛立减、4 满减 |
| `discountValue` | int | 优惠值；满减为金额（分），折扣为折扣率（80 表示 8 折） |
| `thresholdAmount` | int | 使用门槛（分） |
| `maxDiscountAmount` | int | 最高优惠（分），0 表示不限 |
| `termDays` | int | 领取后有效天数 |
| `issueBeginTime` | string | 发放开始时间，`yyyy-MM-dd HH:mm:ss`，可为 null |
| `issueEndTime` | string | 发放结束时间，可为 null |
| `totalNum` | int | 发放总量 |
| `issueNum` | int | 已发放数量 |
| `userLimit` | int | 每人限领 |
| `status` | int | 券模板状态，见 §7 |
| `received` | boolean | 当前用户是否已领过；管理端列表中为 null |
| `available` | boolean | 是否还有余量可领 |

`UserCouponVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 用户券 id（下单时作为 `userCouponId`） |
| `couponId` | long | 券模板 id |
| `name` | string | 券名 |
| `discountType` | int | 优惠类型 |
| `discountValue` | int | 优惠值 |
| `thresholdAmount` | int | 使用门槛（分） |
| `maxDiscountAmount` | int | 最高优惠（分） |
| `termBeginTime` | string | 本张券生效时间，`yyyy-MM-dd HH:mm:ss` |
| `termEndTime` | string | 本张券失效时间，`yyyy-MM-dd HH:mm:ss` |
| `status` | int | 1 未使用、2 已使用、3 已过期 |

`CouponReceiveVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `userCouponId` | long | 新生成的用户券 id |
| `couponId` | long | 券模板 id |

#### 1.6.14 OrderVO / OrderItemVO

`OrderVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 订单 id |
| `orderNo` | string | 对外订单号，格式 `YD` + 毫秒时间戳 + 4 位随机数 |
| `totalAmount` | int | 商品总额（分） |
| `discountAmount` | int | 优惠金额（分） |
| `payAmount` | int | 实付金额（分） |
| `status` | int | 订单状态，见 §7 |
| `createTime` | string | 下单时间，`yyyy-MM-dd HH:mm:ss` |
| `payTime` | string | 支付时间，`yyyy-MM-dd HH:mm:ss`，未支付为 null |
| `items` | array\<OrderItemVO\> | 商品明细 |

`OrderItemVO`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `productId` | long | 商品 id |
| `productName` | string | 下单时商品名快照 |
| `productCover` | string | 下单时封面快照 |
| `price` | int | 单价（分） |
| `quantity` | int | 数量 |
| `discountAmount` | int | 本行分摊优惠（分） |
| `realAmount` | int | 本行实付金额（分） |

### 1.7 错误码表

| code | 含义 | 典型触发条件 |
| --- | --- | --- |
| 200 | 成功 | — |
| 400 | 参数错误 | `@Valid` 校验失败、审核动作非 1/2、赛季结束日期早于开始日期、运动类型无启用规则、运动类型不存在 |
| 401 | 未登录 | 网关缺少/无效 JWT；业务层取不到 `X-User-Id`；登录用户名或密码错误 |
| 403 | 无权限 | 非 ADMIN 访问 `/api/admin/**`；内部接口 `X-Internal-Token` 错误 |
| 404 | 资源不存在 | 运动记录不存在、订单不存在（含非本人） |
| 409 | 状态冲突 | 用户名已存在、赛季名称重复、规则重复、库存不足、优惠券不可用/过期/未达门槛、订单状态不允许操作 |
| 500 | 服务内部错误 | 未捕获异常；并发注册触发唯一索引冲突等 |
| 40001 | 运动记录重复 | 同一用户提交相同 `clientRecordNo` |
| 40002 | 运动数据非法 | 结束时间不晚于开始时间、距离/时长非正、规则单位非 KM/MIN |
| 40003 | 日积分上限 | 已定义，但当前实现为静默截断，不抛出该错误码 |
| 40004 | 记录状态非法 | 已失效（status=3）的记录再次申诉 |
| 40005 | 重复签到 | 当天已签到 |
| 40401 | 用户不存在 | 当前用户被删除 |
| 40402 | 赛季不存在 | 指定 `seasonId` 不存在 |
| 40403 | 商品不存在 | 商品不存在或已下架 |
| 40404 | 优惠券不存在 | 券模板不存在或未发放 |
| 42900 | 请求过于频繁 | 网关限流；领券短锁冲突 |

---

## 2. 认证与用户

### U-01 用户登录

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/auth/login` |
| 下游路径 | `/auth/login` |
| 鉴权 | **公开** |
| 限流 | 5 次/分钟/IP |

**请求体（LoginDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `username` | string | 是 | 用户名 | `@NotBlank` |
| `password` | string | 是 | 明文密码 | `@NotBlank` |

**响应字段（data = LoginVO）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `token` | string | JWT 原文，后续以 `Authorization: Bearer <token>` 携带 |
| `user` | UserVO | 脱敏用户信息，见 §1.6.1 |

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMDAxIn0.signature",
    "user": {
      "id": 1001,
      "username": "runner",
      "nickname": "晨跑者",
      "avatar": "https://cdn.example.com/avatar/1001.png",
      "role": "USER"
    }
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 用户名为空或密码为空 |
| 401 | 用户不存在、被禁用或密码错误（统一提示「用户名或密码错误」） |
| 42900 | 登录接口超过 5 次/分钟 |

---

### U-02 用户注册

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/auth/register` |
| 下游路径 | `/auth/register` |
| 鉴权 | **公开** |

**请求体（RegisterDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `username` | string | 是 | 用户名 | `@NotBlank`、长度 3~30 |
| `password` | string | 是 | 明文密码，服务端 BCrypt 加密后落库 | `@NotBlank`、长度 6~30 |
| `nickname` | string | 否 | 昵称；为空时回退为用户名 | 最长 30 |

**响应字段（data = UserVO）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | long | 新用户 id |
| `username` | string | 用户名 |
| `nickname` | string | 昵称 |
| `avatar` | string | 头像，注册时为 null |
| `role` | string | 固定 `USER` |

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "id": 1002,
    "username": "new_runner",
    "nickname": "新跑者",
    "avatar": null,
    "role": "USER"
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 用户名/密码为空或长度不符合 |
| 409 | 用户名已存在 |
| 500 | 并发注册同时通过查重，由唯一索引兜底抛出未捕获异常 |

---

### U-03 查询当前登录用户

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/user/me` |
| 下游路径 | `/user/me` |
| 鉴权 | **登录** |

**请求参数**：无。

**响应字段（data = UserVO）**：见 §1.6.1。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "id": 1001,
    "username": "runner",
    "nickname": "晨跑者",
    "avatar": "https://cdn.example.com/avatar/1001.png",
    "role": "USER"
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 / token 失效 / 业务层取不到用户 id |
| 40401 | 用户已不存在 |

---

### U-04 内部批量查询用户摘要

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | 无（不经网关） |
| 下游路径 | `/internal/users` |
| 鉴权 | **内部**（`X-Internal-Token`） |

> 仅供服务间调用，不经过网关。当前由积分服务 `UserClient`（OpenFeign）在榜单场景调用。

**请求参数（Query）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `ids` | array\<long\> | 是 | 用户 id 列表，可写成 `ids=1,2` 或重复 `ids=1&ids=2` |

**请求头**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `X-Internal-Token` | string | 是 | 必须与 `yuedong.internal.token` 配置一致 |

**响应字段（裸数组，不包 R）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `[].id` | long | 用户 id |
| `[].username` | string | 登录名 |
| `[].nickname` | string | 昵称 |
| `[].avatar` | string | 头像，可为 null |

**成功示例**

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

| code | 触发条件 |
| --- | --- |
| 403 | `X-Internal-Token` 缺失或与配置不一致；由全局异常处理器返回统一错误体 `code=403`（HTTP 状态码仍为 200） |

---

## 3. 运动

### S-01 查询启用的运动类型

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/sport/types` |
| 下游路径 | `/sport/types` |
| 鉴权 | **公开** |

**请求参数**：无。

**响应字段（data = array\<SportType\>）**：见 §1.6.3，按 `sort` 升序，仅 `status=1`。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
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
}
```

**主要错误**：无业务错误；网关侧可能返回 42900（限流）。

---

### S-02 查询全部积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/sport/rules` |
| 下游路径 | `/sport/rules` |
| 鉴权 | **公开** |

**请求参数**：无。

**响应字段（data = array\<SportPointsRule\>）**：见 §1.6.4，按 `sportType` 升序，包含启用与停用规则。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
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
}
```

**主要错误**：无业务错误；网关侧可能返回 42900。

---

### S-03 提交运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/sport/records` |
| 下游路径 | `/sport/records` |
| 鉴权 | **登录** |

**请求体（SportRecordFormDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验/约束 |
| --- | --- | --- | --- | --- |
| `sportType` | int | 是 | 运动类型 id | `@NotNull`；该类型必须存在启用规则 |
| `distance` | int | 否 | 距离（米） | 规则单位为 `KM` 时必须大于 0 |
| `duration` | int | 是 | 时长（秒） | `@NotNull`；规则单位为 `MIN` 时必须大于 0 |
| `calories` | int | 否 | 卡路里 | 未填按 0 落库 |
| `startTime` | string | 是 | 开始时间，`yyyy-MM-dd HH:mm:ss` | `@NotNull` |
| `endTime` | string | 是 | 结束时间，`yyyy-MM-dd HH:mm:ss` | `@NotNull`，且必须严格晚于 `startTime` |
| `source` | int | 否 | 来源：1 手动、2 设备、3 第三方 | 默认 1 |
| `clientRecordNo` | string | 是 | 客户端幂等号，同一用户下唯一 | `@NotBlank` |
| `deviceId` | string | 否 | 设备标识 | — |

**响应字段（data = long）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | long | 新创建的运动记录 id |

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": 9001
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败；该运动类型暂无启用的积分规则 |
| 40001 | 同一用户重复提交相同 `clientRecordNo` |
| 40002 | 结束时间不晚于开始时间、距离必须大于 0、时长必须大于 0、积分规则单位错误 |
| 401 | 未登录 |

---

### S-04 分页查询我的运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/sport/records/page` |
| 下游路径 | `/sport/records/page` |
| 鉴权 | **登录** |

**请求参数（SportRecordPageQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `sportType` | int | 否 | 运动类型过滤 |
| `beginTime` | string | 否 | 开始时间下界，`yyyy-MM-dd HH:mm:ss`，按运动开始时间过滤 |
| `endTime` | string | 否 | 开始时间上界，格式同上 |

**响应字段（data = PageDTO\<SportRecordVO\>）**：分页结构见 §1.4，记录字段见 §1.6.5；按 `startTime` 倒序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 1,
    "pages": 1,
    "list": [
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
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 500 | 时间格式非法（`@DateTimeFormat` 转换失败，未单独捕获，走兜底处理器） |
| 401 | 未登录 |

---

### S-05 查询我的运动记录详情

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/sport/records/{id}` |
| 下游路径 | `/sport/records/{id}` |
| 鉴权 | **登录** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 运动记录 id |

**响应字段（data = SportRecordVO）**：见 §1.6.5。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |
| 404 | 记录不存在，或不属于当前用户（统一按不存在处理） |

---

### S-06 删除（申诉）我的运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `DELETE` |
| 对外路径 | `/api/sport/records/{id}` |
| 下游路径 | `/sport/records/{id}` |
| 鉴权 | **登录** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 运动记录 id |

**行为说明**：不做物理删除，将记录 `status` 置为 `2`（审核中），等待管理员审核；不直接扣回积分。

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功无数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 40004 | 记录已失效（status=3），不允许再次提交 |
| 401 | 未登录 |
| 404 | 记录不存在或非本人 |

---

### S-07 管理端查询全部积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/admin/sport/rules` |
| 下游路径 | `/admin/sport/rules` |
| 鉴权 | **ADMIN** |

**请求参数**：无。

**响应字段（data = array\<SportPointsRule\>）**：见 §1.6.4，包含停用规则，按 `sportType` 升序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |

---

### S-08 管理端新增积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/admin/sport/rules` |
| 下游路径 | `/admin/sport/rules` |
| 鉴权 | **ADMIN** |

**请求体（RuleFormDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验/约束 |
| --- | --- | --- | --- | --- |
| `sportType` | int | 是 | 运动类型 id | `@NotNull`，类型必须存在 |
| `unitValue` | int | 是 | 每多少个单位计一次分 | `@NotNull` |
| `unit` | string | 是 | 计量单位 | `@NotBlank`，只支持 `KM` / `MIN` |
| `pointsPerUnit` | int | 是 | 每单位积分 | `@NotNull` |
| `singleCap` | int | 否 | 单次上限 | 默认 0（不限） |
| `dailyCap` | int | 否 | 每日上限 | 默认 0（不限） |
| `status` | int | 否 | 1 启用、0 停用 | 默认 1 |
| `remark` | string | 否 | 备注 | — |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败；运动类型不存在 |
| 401 / 403 | 未登录 / 非管理员 |
| 409 | 该运动类型已配置规则（唯一索引冲突） |

---

### S-09 管理端修改积分规则

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/sport/rules/{id}` |
| 下游路径 | `/admin/sport/rules/{id}` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 规则 id |

**请求体（RuleFormDTO）**：字段与校验同 S-08，整体覆盖可编辑字段。

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败 |
| 401 / 403 | 未登录 / 非管理员 |
| 404 | 积分规则不存在 |
| 409 | 修改后的运动类型已被其他规则占用 |

---

### S-10 管理端分页查询全部运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/admin/records/page` |
| 下游路径 | `/admin/records/page` |
| 鉴权 | **ADMIN** |

**请求参数（AdminRecordPageQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `userId` | long | 否 | 指定用户 |
| `status` | int | 否 | 记录状态：0 待计算、1 已计分、2 审核中、3 已失效 |
| `sportType` | int | 否 | 运动类型 |
| `beginTime` | string | 否 | 开始时间下界，`yyyy-MM-dd HH:mm:ss` |
| `endTime` | string | 否 | 开始时间上界，格式同上 |

**响应字段（data = PageDTO\<SportRecordVO\>）**：分页结构见 §1.4，记录字段见 §1.6.5；按 `createTime` 倒序，不做用户隔离。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 1,
    "pages": 1,
    "list": [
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
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 500 | 时间格式非法（`@DateTimeFormat` 转换失败，未单独捕获，走兜底处理器） |
| 401 / 403 | 未登录 / 非管理员 |

---

### S-11 管理端审核运动记录

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/records/{id}/audit` |
| 下游路径 | `/admin/records/{id}/audit` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 运动记录 id |

**请求体（AuditFormDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `action` | int | 是 | 1 通过、2 判定无效 | `@NotNull`，仅接受 1/2 |
| `reason` | string | 否 | 审核原因/备注 | 非空时写入记录 `remark` |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**

- `action=1`：记录状态置为 `1`（已计分），不补发积分事件。
- `action=2`：记录状态置为 `3`（已失效），写入审核流水，并发送 `SportRecordInvalidatedEvent`，由积分服务生成负数调整流水扣回积分。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 审核动作非 1/2 |
| 401 / 403 | 未登录 / 非管理员 |
| 404 | 运动记录不存在 |

---

## 4. 积分、签到、榜单与赛季

### P-01 查询今日积分汇总

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/points/today` |
| 下游路径 | `/points/today` |
| 鉴权 | **登录** |

**请求参数**：无。

**响应字段（data = PointsTodayVO）**：见 §1.6.6。`items` 固定为 3 条：

| type | typeName | maxPoints |
| --- | --- | --- |
| 1 | 运动积分 | 全局日上限 `yuedong.points.daily-total-cap`，默认 100 |
| 2 | 签到 | 0（不展示进度） |
| 4 | 调整 | 0（不展示进度） |

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "totalPoints": 21,
    "items": [
      {"type": 1, "typeName": "运动积分", "points": 10, "maxPoints": 100},
      {"type": 2, "typeName": "签到", "points": 11, "maxPoints": 0},
      {"type": 4, "typeName": "调整", "points": 0, "maxPoints": 0}
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |

---

### P-02 分页查询我的积分流水

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/points/records/page` |
| 下游路径 | `/points/records/page` |
| 鉴权 | **登录** |

**请求参数（PointsPageQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `type` | int | 否 | 积分类型：1 运动、2 签到、3 连续签到奖励、4 调整；为空不限 |

**响应字段（data = PageDTO\<PointsRecordVO\>）**：分页结构见 §1.4，流水字段见 §1.6.7；按创建时间倒序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 1,
    "pages": 1,
    "list": [
      {
        "id": 5001,
        "pointsType": 1,
        "pointsTypeName": "运动积分",
        "points": 10,
        "bizDate": "2026-11-24",
        "remark": "运动积分",
        "createTime": "2026-11-24 07:35:01"
      }
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |

---

### P-03 今日签到

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/sign-records` |
| 下游路径 | `/sign-records` |
| 鉴权 | **登录** |

**请求参数**：无。

**响应字段（data = SignResultVO）**：见 §1.6.8。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "signDays": 7,
    "signPoints": 1,
    "rewardPoints": 10,
    "totalPoints": 11
  }
}
```

**业务规则**：基础分 1 分；连续签到第 7 天奖励 10 分、第 14 天奖励 20 分、第 28 天奖励 40 分，其余天数无额外奖励。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 40005 | 今日已签到 |
| 401 | 未登录 |

---

### P-04 查询签到日历

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/sign-records` |
| 下游路径 | `/sign-records` |
| 鉴权 | **登录** |

**请求参数（Query）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `month` | string | 否 | 月份，格式 `yyyy-MM`；缺省为当前月 |

**响应字段（data = SignRecordVO）**：见 §1.6.8。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "month": "2026-11",
    "signedDays": [1, 2, 3, 4, 5, 6, 7, 24],
    "continuousDays": 7
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 500 | `month` 不是合法的 `yyyy-MM`（`DateTimeParseException` 未单独捕获，走兜底处理器） |
| 401 | 未登录 |

---

### P-05 查询赛季总榜

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/boards/total` |
| 下游路径 | `/boards/total` |
| 鉴权 | **公开**（登录可选，登录时附带我的排名） |

**请求参数（BoardQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `seasonId` | int | 否 | 赛季 id；为空或 0 时取当前赛季 |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |

**响应字段（data = BoardVO）**：见 §1.6.9。`list` 仅本接口填充；未登录时 `myRank` / `myPoints` 为 null。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "seasonId": 3,
    "seasonName": "2026年11月赛季",
    "myRank": 12,
    "myPoints": 86,
    "total": 128,
    "pages": 13,
    "list": [
      {
        "rank": 1,
        "userId": 1008,
        "nickname": "夜跑达人",
        "avatar": "https://cdn.example.com/avatar/1008.png",
        "points": 420
      }
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 40402 | 指定的 `seasonId` 不存在 |

---

### P-06 查询我的赛季排名

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/boards/total/my-rank` |
| 下游路径 | `/boards/total/my-rank` |
| 鉴权 | **公开**（登录可选） |

**请求参数（Query）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `seasonId` | int | 否 | 赛季 id；为空或 0 时取当前赛季 |

**响应字段（data = BoardVO）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `seasonId` | int | 赛季 id |
| `seasonName` | string | 赛季名称 |
| `myRank` | int | 我的名次；未上榜为 0 |
| `myPoints` | int | 我的赛季积分 |
| `total` / `pages` / `list` | — | 登录时未赋值（null）；未登录时为空榜：0 / 0 / `[]` |

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "seasonId": 3,
    "seasonName": "2026年11月赛季",
    "myRank": 12,
    "myPoints": 86,
    "total": null,
    "pages": null,
    "list": null
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 40402 | 指定的 `seasonId` 不存在 |

---

### P-07 查询赛季列表

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/boards/seasons` |
| 下游路径 | `/boards/seasons` |
| 鉴权 | **公开** |

**请求参数**：无。

**响应字段（data = array\<SeasonVO\>）**：见 §1.6.9，按赛季 id 倒序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
    {
      "id": 3,
      "name": "2026年11月赛季",
      "beginDate": "2026-11-01",
      "endDate": "2026-11-30",
      "status": 1
    }
  ]
}
```

**主要错误**：无业务错误。

---

### P-08 管理端查询全部赛季

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/admin/seasons` |
| 下游路径 | `/admin/seasons` |
| 鉴权 | **ADMIN** |

**请求参数**：无。

**响应字段（data = array\<Season\>）**：见 §1.6.10，直接返回实体（含创建/更新时间），包含已结束赛季。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |

---

### P-09 管理端新建赛季

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/admin/seasons` |
| 下游路径 | `/admin/seasons` |
| 鉴权 | **ADMIN** |

**请求体（SeasonFormDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `name` | string | 是 | 赛季名称，全表唯一 | `@NotBlank` |
| `beginDate` | string | 是 | 开始日期，`yyyy-MM-dd` | `@NotNull` |
| `endDate` | string | 是 | 结束日期，`yyyy-MM-dd` | `@NotNull`，不得早于 `beginDate` |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：新建赛季初始状态固定为 `1`（进行中）。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败；结束日期早于开始日期 |
| 401 / 403 | 未登录 / 非管理员 |
| 409 | 赛季名称已存在 |

---

### P-10 管理端结束赛季

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/seasons/{id}/close` |
| 下游路径 | `/admin/seasons/{id}/close` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | int | 是 | 赛季 id |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：赛季状态置为 `2`（已结束），不影响历史流水与榜单数据。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |
| 40402 | 赛季不存在 |

---

## 5. 商品、优惠券与订单

### M-01 查询商品分类

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/products/categories` |
| 下游路径 | `/products/categories` |
| 鉴权 | **公开** |

**请求参数**：无。

**响应字段（data = array\<ProductCategory\>）**：见 §1.6.11，仅 `status=1`，按 `sort` 升序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
    {
      "id": 1,
      "name": "运动服饰",
      "sort": 1,
      "status": 1,
      "createTime": "2026-11-01T00:00:00",
      "updateTime": "2026-11-01T00:00:00"
    }
  ]
}
```

**主要错误**：无业务错误。

---

### M-02 分页查询上架商品

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/products/page` |
| 下游路径 | `/products/page` |
| 鉴权 | **公开** |

**请求参数（ProductPageQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `categoryId` | long | 否 | 分类过滤 |
| `keyword` | string | 否 | 商品名称模糊匹配 |
| `status` | int | 否 | 前台忽略此参数，服务端强制只查 `status=1` |

**响应字段（data = PageDTO\<ProductVO\>）**：分页结构见 §1.4，商品字段见 §1.6.12；按创建时间倒序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 1,
    "pages": 1,
    "list": [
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
    ]
  }
}
```

**主要错误**：无业务错误。

---

### M-03 查询商品详情

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/products/{id}` |
| 下游路径 | `/products/{id}` |
| 鉴权 | **公开** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 商品 id |

**响应字段（data = ProductDetailVO）**：见 §1.6.12。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 40403 | 商品不存在或已下架 |

---

### M-04 管理端分页查询全部商品

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/admin/products/page` |
| 下游路径 | `/admin/products/page` |
| 鉴权 | **ADMIN** |

**请求参数（ProductPageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `categoryId` | long | 否 | 分类过滤 |
| `keyword` | string | 否 | 商品名称模糊匹配 |
| `status` | int | 否 | 上下架状态过滤；为空则查全部（含下架） |

**响应字段（data = PageDTO\<ProductVO\>）**：见 §1.6.12。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 2,
    "pages": 1,
    "list": [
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
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |

---

### M-05 管理端新增商品

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/admin/products` |
| 下游路径 | `/admin/products` |
| 鉴权 | **ADMIN** |

**请求体（ProductFormDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `categoryId` | long | 是 | 分类 id | `@NotNull` |
| `name` | string | 是 | 商品名称 | `@NotBlank` |
| `subtitle` | string | 否 | 副标题 | — |
| `price` | int | 是 | 单价（分） | `@NotNull` |
| `stock` | int | 是 | 库存 | `@NotNull` |
| `coverUrl` | string | 否 | 封面图 | — |
| `images` | array\<string\> | 否 | 轮播图地址数组，落库为 JSON | — |
| `detail` | string | 否 | 图文详情 | — |
| `status` | int | 否 | 0 下架、1 上架 | 默认 1 |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：新增时服务端强制将销量 `sold` 置 0。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败 |
| 401 / 403 | 未登录 / 非管理员 |

---

### M-06 管理端编辑商品

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/products/{id}` |
| 下游路径 | `/admin/products/{id}` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 商品 id |

**请求体（ProductFormDTO）**：字段与校验同 M-05。

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：库存按表单值直接覆盖，不经过扣减 SQL，仅用于运营修正；销量不通过本接口修改。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败 |
| 401 / 403 | 未登录 / 非管理员 |
| 40403 | 商品不存在 |

---

### M-07 管理端修改商品上下架状态

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/products/{id}/status` |
| 下游路径 | `/admin/products/{id}/status` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 商品 id |

**Query 参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `status` | int | 是 | 0 下架、1 上架 |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 缺少 `status` 参数 |
| 401 / 403 | 未登录 / 非管理员 |
| 40403 | 商品不存在 |

---

### M-08 查询领券中心可领取优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/user-coupons/available` |
| 下游路径 | `/user-coupons/available` |
| 鉴权 | **登录**（网关要求；服务层本身支持匿名浏览） |

**请求参数**：无。

**响应字段（data = array\<CouponVO\>）**：见 §1.6.13。仅返回 `status=3` 且当前时间处于发放窗口内的券；`received` 表示当前用户是否已领过，`available` 表示是否还有余量。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |

---

### M-09 领取优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/user-coupons/{couponId}/receive` |
| 下游路径 | `/user-coupons/{couponId}/receive` |
| 鉴权 | **登录** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `couponId` | long | 是 | 券模板 id |

**响应字段（data = CouponReceiveVO）**：见 §1.6.13。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "userCouponId": 8001,
    "couponId": 7001
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |
| 409 | 超出每人限领数量；优惠券已领完；尚未开始发放；发放已结束 |
| 40404 | 优惠券不存在或未发放（status≠3） |
| 42900 | 同一用户同一券 5 秒内重复领取，被 Redis 短锁拦截 |

---

### M-10 分页查询我的优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/user-coupons/page` |
| 下游路径 | `/user-coupons/page` |
| 鉴权 | **登录** |

**请求参数（UserCouponQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `status` | int | 否 | 1 未使用、2 已使用、3 已过期；为空不限 |

**响应字段（data = PageDTO\<UserCouponVO\>）**：分页结构见 §1.4，字段见 §1.6.13；按领取时间倒序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 1,
    "pages": 1,
    "list": [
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
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |

---

### M-11 管理端查询全部优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/admin/coupons/list` |
| 下游路径 | `/admin/coupons/list` |
| 鉴权 | **ADMIN** |

**请求参数**：无。

**响应字段（data = array\<CouponVO\>）**：见 §1.6.13，按创建时间倒序，不做状态过滤；管理端列表的 `received` / `available` 为 null。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": [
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
  ]
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |

---

### M-12 管理端创建优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/admin/coupons` |
| 下游路径 | `/admin/coupons` |
| 鉴权 | **ADMIN** |

**请求体（CouponFormDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验/默认值 |
| --- | --- | --- | --- | --- |
| `name` | string | 是 | 券名 | `@NotBlank` |
| `discountType` | int | 是 | 1 每满减、2 折扣、3 无门槛立减、4 满减 | `@NotNull` |
| `discountValue` | int | 是 | 优惠值（分；折扣时为折扣率） | `@NotNull` |
| `thresholdAmount` | int | 否 | 使用门槛（分） | 默认 0 |
| `maxDiscountAmount` | int | 否 | 最高优惠（分），0 不限 | 默认 0 |
| `totalNum` | int | 是 | 发放总量 | `@NotNull` |
| `userLimit` | int | 是 | 每人限领 | `@NotNull` |
| `issueBeginTime` | string | 否 | 发放开始时间，`yyyy-MM-dd HH:mm:ss` | — |
| `issueEndTime` | string | 否 | 发放结束时间，`yyyy-MM-dd HH:mm:ss` | — |
| `termDays` | int | 否 | 领取后有效天数 | 默认 30 |
| `termBeginTime` | string | 否 | 固定有效期开始，`yyyy-MM-dd HH:mm:ss` | — |
| `termEndTime` | string | 否 | 固定有效期结束，`yyyy-MM-dd HH:mm:ss` | — |
| `status` | int | 否 | 初始状态 | 默认 3（发放中） |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：创建时服务端将已发放数 `issueNum`、已核销数 `usedNum` 置 0。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败 |
| 401 / 403 | 未登录 / 非管理员 |

---

### M-13 管理端开始发放优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/coupons/{id}/issue` |
| 下游路径 | `/admin/coupons/{id}/issue` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 券模板 id |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：状态置为 `3`（发放中）；若 `issueBeginTime` 为空则补为当前时间，已有值则保留。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |
| 40404 | 优惠券不存在 |

---

### M-14 管理端暂停发放优惠券

| 项 | 值 |
| --- | --- |
| 方法 | `PUT` |
| 对外路径 | `/api/admin/coupons/{id}/pause` |
| 下游路径 | `/admin/coupons/{id}/pause` |
| 鉴权 | **ADMIN** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | long | 是 | 券模板 id |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：状态置为 `5`（暂停）；暂停后用户无法再领取，已领取的券仍可正常使用。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 / 403 | 未登录 / 非管理员 |
| 40404 | 优惠券不存在 |

---

### M-15 创建订单

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/orders` |
| 下游路径 | `/orders` |
| 鉴权 | **登录** |

**请求体（OrderCreateDTO）**

| 字段 | 类型 | 必填 | 说明 | 校验/约束 |
| --- | --- | --- | --- | --- |
| `productId` | long | 是 | 商品 id | `@NotNull`，商品必须存在且上架 |
| `quantity` | int | 是 | 数量 | `@NotNull`、`@Min(1)`，默认 1 |
| `userCouponId` | long | 否 | 使用的用户券 id（`UserCouponVO.id`） | 必须属于本人、状态未使用、在有效期内 |
| `requestId` | string | 是 | 客户端下单请求号 | `@NotBlank`，同一用户下幂等 |

**响应字段（data = OrderVO）**：见 §1.6.14，新订单状态为 `0`（待支付）。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 400 | 参数校验失败（如 `requestId` 为空、数量小于 1） |
| 401 | 未登录 |
| 40403 | 商品不存在或已下架 |
| 40404 | 使用的券模板不存在 |
| 409 | 优惠券不可用/已过期/未达使用门槛；商品库存不足 |

---

### M-16 订单支付（模拟）

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/orders/{orderId}/pay` |
| 下游路径 | `/orders/{orderId}/pay` |
| 鉴权 | **登录** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `orderId` | long | 是 | 订单 id |

**响应字段（data = OrderVO）**：见 §1.6.14，支付后 `status=1`，`payTime` 有值。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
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
}
```

**行为说明**：不接入第三方支付，直接把待支付订单置为已支付；已支付订单重复调用直接返回当前订单（幂等）。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |
| 404 | 订单不存在或非本人 |
| 409 | 订单状态不允许支付（非 0 且非 1） |

---

### M-17 取消订单

| 项 | 值 |
| --- | --- |
| 方法 | `POST` |
| 对外路径 | `/api/orders/{orderId}/cancel` |
| 下游路径 | `/orders/{orderId}/cancel` |
| 鉴权 | **登录** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `orderId` | long | 是 | 订单 id |

**响应字段（data = null）**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `data` | null | 成功时无业务数据 |

**成功示例**

```json
{"code":200,"msg":"OK","data":null}
```

**行为说明**：仅待支付（0）订单可取消，状态置为 `2`，回补库存与销量，并将已核销的用户券从 `2` 退回 `1`、回退券模板核销数；已取消订单重复取消直接返回成功。

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |
| 404 | 订单不存在或非本人 |
| 409 | 当前订单状态不允许取消（非 0 且非 2） |

---

### M-18 分页查询我的订单

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/orders/page` |
| 下游路径 | `/orders/page` |
| 鉴权 | **登录** |

**请求参数（OrderQuery，继承 PageQuery）**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `pageNo` | int | 否 | 页码，默认 1 |
| `pageSize` | int | 否 | 每页条数，默认 10，最大 100 |
| `status` | int | 否 | 订单状态过滤，为空不限 |

**响应字段（data = PageDTO\<OrderVO\>）**：分页结构见 §1.4，订单字段见 §1.6.14；按创建时间倒序。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
    "total": 1,
    "pages": 1,
    "list": [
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
    ]
  }
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |

---

### M-19 查询订单详情

| 项 | 值 |
| --- | --- |
| 方法 | `GET` |
| 对外路径 | `/api/orders/{orderId}` |
| 下游路径 | `/orders/{orderId}` |
| 鉴权 | **登录** |

**路径参数**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `orderId` | long | 是 | 订单 id |

**响应字段（data = OrderVO）**：见 §1.6.14。

**成功示例**

```json
{
  "code": 200,
  "msg": "OK",
  "data": {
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
}
```

**主要错误**

| code | 触发条件 |
| --- | --- |
| 401 | 未登录 |
| 404 | 订单不存在或非本人（统一按不存在处理） |

---

## 6. Agent 对外接口附录

Agent 为 Python FastAPI 服务，监听 8090，网关以 `/agent/**` 直连转发且不做 `StripPrefix`。

**鉴权与身份**

- 网关未将 `/agent/**` 列入公开路径，因此经网关访问时必须携带 `Authorization: Bearer <JWT>`。
- Agent 不自行解析 JWT，用户身份取自网关注入的 `X-User-Id`；缺少该头按未认证返回 401。
- 对话类接口会把上游 `Authorization` 透传给 MCP 工具。

**响应与错误格式**

- 会话、消息、记忆、归档类接口的成功响应由 Memory Service 返回原始 JSON（非 `R{code,msg,data}` 结构），字段按前端驼峰结构序列化；健康检查与对话接口由 Agent 直接返回 JSON。
- 失败由 FastAPI 返回 HTTP 状态码 + `{"detail": "错误说明"}`。
- `503` 表示 Memory Service / LLM / MCP 不可用；`404` 表示会话/记忆不存在；`409` 表示会话忙、重复请求或租约失效。

| 编号 | 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- | --- |
| A-01 | `GET` | `/agent/health` | 网关 Bearer（Agent 自身不校验用户） | 健康检查，返回 `status`、`model`、`llm_configured`、`memory` |
| A-02 | `GET` | `/agent/conversations` | 登录 | 列出当前用户未删除会话，`limit` 1~100，默认 50，按最近活跃倒序 |
| A-03 | `POST` | `/agent/conversations` | 登录 | 新建空会话，返回会话对象 |
| A-04 | `GET` | `/agent/conversations/{conversation_id}/messages` | 登录 | 按 `seq` 向前翻页拉取消息；`before_seq≥1`、`limit` 1~200（默认 50） |
| A-05 | `PATCH` | `/agent/conversations/{conversation_id}` | 登录 | 修改会话标题，Body：`{"title": "1~100 字符"}` |
| A-06 | `DELETE` | `/agent/conversations/{conversation_id}` | 登录 | 软删除会话，归档成功后清理正文；长期记忆保留 |
| A-07 | `POST` | `/agent/conversations/{conversation_id}/archive` | 登录 | 手动触发归档，返回 `jobId` 供轮询 |
| A-08 | `GET` | `/agent/conversations/{conversation_id}/archive` | 登录 | 返回最新归档快照元数据；无归档时 404 |
| A-09 | `GET` | `/agent/memories` | 登录 | 列出当前用户 active 状态长期记忆，`limit` 1~200，默认 100 |
| A-10 | `POST` | `/agent/memories/forget-preview` | 登录 | 自然语言召回待忘记忆候选，Body：`{"query": "1~500 字符"}`；仅预览不删除 |
| A-11 | `DELETE` | `/agent/memories/{memory_id}` | 登录 | 删除一条长期记忆（置为 deleted，保留历史版本） |
| A-12 | `POST` | `/agent/chat/stream` | 登录 + Bearer 透传 | SSE 流式对话，详见下方 |
| A-13 | `POST` | `/agent/chat` | 登录 + Bearer 透传 | 非流式对话，返回完整回答与工具步骤 |

**A-01 健康检查响应示例**

```json
{
  "status": "UP",
  "model": "deepseek-chat",
  "llm_configured": true,
  "memory": "UP"
}
```

> Memory Service 不可用时 `status=DEGRADED`、`memory=DOWN`，但进程仍返回 200。

**A-12 / A-13 对话请求体（ChatRequest）**

| 字段 | 类型 | 必填 | 说明 | 校验 |
| --- | --- | --- | --- | --- |
| `message` | string | 是 | 用户消息 | 长度 1~2000 |
| `conversation_id` | string | 否 | 会话 id；为空时新建会话 | — |
| `client_message_id` | string | 否 | 客户端幂等键，同一会话内重复提交返回 409 | 最长 36 |

**A-12 SSE 事件顺序**

```
event: start
data: {...}

event: delta
data: {...}

event: tool
data: {...}

event: done
data: {...}
```

- 事件顺序：`start` → 一个或多个 `delta` / `tool` → `done` 或 `error`。
- 响应头包含 `Cache-Control: no-cache`、`Connection: keep-alive`、`X-Accel-Buffering: no`。
- 前置校验在开始流之前完成：会话不存在 404；会话正在生成回复 409；重复消息 409；租约失效 409；Memory Service 不可用 503。

**A-13 非流式对话**

返回完整回答与工具步骤（由 `run_chat` 组装）；LLM 或 MCP 不可用返回 503，未知异常返回 500。

**Agent 主要错误**

| HTTP 状态 | 触发条件 |
| --- | --- |
| 401 | 缺少 Bearer token；缺少 `X-User-Id`；用户身份不是整数 |
| 404 | 会话/记忆/归档不存在或不属于当前用户 |
| 409 | 会话正在生成回复；重复消息；生成租约失效 |
| 503 | Memory Service / LLM / MCP 不可用 |
| 500 | Agent 内部未知异常（非流式接口） |

---

## 7. 状态与枚举

### 7.1 运动记录状态（`sport_record.status`）

| 值 | 名称 | 说明 |
| --- | --- | --- |
| 0 | 待计算 | 保留状态，当前创建记录直接进入 1 |
| 1 | 已计分 | 创建成功后的默认状态；审核通过也回到此状态 |
| 2 | 审核中 | 用户删除/申诉后进入，等待管理员审核 |
| 3 | 已失效 | 管理员判定无效；不可再次申诉，积分会被扣回 |

### 7.2 积分类型（`sport_points_record.points_type`）

| 值 | 名称 | 说明 |
| --- | --- | --- |
| 1 | 运动积分 | 运动记录事件生成，受日上限约束 |
| 2 | 签到 | 每日签到（当前实现把基础分与连续奖励合并为一笔，类型记为 2） |
| 3 | 连续签到奖励 | 类型码已定义；当前签到实现不单独落该类型 |
| 4 | 调整 | 运动记录失效后的负数扣回流水 |

### 7.3 订单状态（`sport_order.status`）

| 值 | 名称 | 说明 |
| --- | --- | --- |
| 0 | 待支付 | 下单初始状态 |
| 1 | 已支付 | 调用支付接口后进入 |
| 2 | 已取消 | 用户取消或超时 30 分钟自动关单 |
| 3 | 已完成 | 枚举中定义，当前无接口流转到该状态 |
| 4 | 已退款 | 枚举中定义，当前无接口流转到该状态 |

### 7.4 优惠券模板状态（`coupon.status`）

| 值 | 名称 | 说明 |
| --- | --- | --- |
| 1 | 待发放 | 实体注释定义 |
| 2 | 未开始 | 实体注释定义 |
| 3 | 发放中 | 当前服务实际使用；可被领取 |
| 4 | 已结束 | 实体注释定义 |
| 5 | 暂停 | 当前服务实际使用；不可再领取 |

### 7.5 用户券状态（`user_coupon.status`）

| 值 | 名称 | 说明 |
| --- | --- | --- |
| 1 | 未使用 | 领取后的初始状态；取消订单会从 2 退回 1 |
| 2 | 已使用 | 下单核销后进入 |
| 3 | 已过期 | 查询筛选项定义；当前无定时任务主动写入 |

### 7.6 角色（`yd_user.role`）

| 值 | 说明 |
| --- | --- |
| `USER` | 普通用户，自助注册默认角色 |
| `ADMIN` | 管理员，可访问 `/api/admin/**` |

### 7.7 积分规则单位（`sport_points_rule.unit`）

| 值 | 说明 |
| --- | --- |
| `KM` | 按距离计分：米 → 公里，除以 `unitValue` 后向下取整 |
| `MIN` | 按时长计分：秒 → 分钟，除以 `unitValue` 后向下取整 |

### 7.8 其他枚举

| 枚举 | 取值 |
| --- | --- |
| 运动来源 `source` | 1 手动、2 设备、3 第三方 |
| 赛季状态 `season.status` | 0 未开始、1 进行中、2 已结束 |
| 商品状态 `product.status` | 0 下架、1 上架 |
| 商品分类状态 `product_category.status` | 0 停用、1 启用 |
| 优惠类型 `coupon.discount_type` | 1 每满减、2 折扣、3 无门槛立减、4 满减 |
| 用户状态 `yd_user.status` | 0 禁用、1 启用（不对外返回） |

---

## 8. 重要业务说明

### 8.1 幂等键

| 场景 | 幂等键 | 实现方式 | 重复提交结果 |
| --- | --- | --- | --- |
| 运动记录提交 | `clientRecordNo` | `sport_record` 唯一索引 `(user_id, client_record_no)` | 返回 `40001` |
| 积分入账 | `bizKey` | `sport_points_record` 唯一索引 `(user_id, biz_key)`；运动 `sport:{recordId}`、签到 `sign:{date}`、扣回 `adjust:{recordId}` | 已存在则忽略 |
| 下单 | `requestId` | 先按 `(userId, requestId)` 查询；`sport_order` 唯一索引 `uk_request_id` 兜底 | 返回首次创建的订单 |
| 领券 | `user_coupon.request_id` | 每次领取由服务端生成 UUID；唯一索引兜底 | 数据库拒绝重复插入 |
| Agent 对话 | `client_message_id` | Memory Service 会话内去重 | 返回 409 |

### 8.2 日积分上限

- 单运动类型上限：`sport_points_rule.daily_cap`，0 表示不限；创建运动记录时作为快照放入事件。
- 全类型每日总上限：`yuedong.points.daily-total-cap`，默认 **100**。
- 判定与累加在 Redis Lua 脚本 `add_points.lua` 中原子完成，先按「类型上限」和「总上限」裁剪，再累加；并发下不会超额发放。
- 达到上限时返回实得积分 0，**静默不记流水**，接口仍成功；`ErrorCode.DAILY_POINTS_LIMIT(40003)` 目前只定义未使用。
- Redis 计数 key 缺失时，会按当日已落库运动积分回填，避免重复使用额度。

### 8.3 领券并发控制

领券采用三层防护：

1. **Redis 短锁**：key 为 `yuedong:lock:coupon:receive:{couponId}:{userId}`，`setIfAbsent` 5 秒过期；获取失败返回 `42900`（领取过于频繁）。
2. **条件更新占名额**：`CouponMapper.incrIssueNum` 要求券处于发放中且未超总量，返回 0 表示已领完，返回 `409`。
3. **唯一索引兜底**：`user_coupon.request_id` 唯一索引防止同一请求重复落库。

Redis 锁在事务完成后释放（`afterCompletion`），避免其他线程在数据提交前读到旧计数。

### 8.4 订单状态机

```
             pay
  0 待支付 ─────────▶ 1 已支付
      │
      │ cancel / 超时 30 分钟自动关单
      ▼
  2 已取消
```

- 下单：校验商品上架 → 校验用户券（归属、未使用、有效期内）→ 试算优惠 → 原子扣库存 → 写订单/明细 → 用户券置为已使用、券模板核销数 +1。
- 支付：仅 `0 → 1`；已支付重复调用幂等返回当前订单；其他状态返回 `409`。
- 取消：仅 `0 → 2`；回补库存与销量，用户券 `2 → 1` 并回退券模板核销数；已取消重复调用幂等成功。
- 超时关单：每 5 分钟扫描一次，取消创建超过 30 分钟仍未支付的订单，每次最多 100 条。
- `3 已完成`、`4 已退款` 目前只有枚举定义，没有对应接口流转。

### 8.5 运动积分计算

- 单位数 = 距离(km) / `unitValue` 或 时长(min) / `unitValue`，向下取整。
- 原始积分 = 单位数 × `pointsPerUnit`，再按 `singleCap`（>0 时）截断，结果不小于 0。
- 日上限不在运动服务处理，由积分服务按事件快照执行。
- 运动记录创建成功后状态直接为 `1 已计分`；审核判定无效时 `3 已失效` 并发送扣回事件。

### 8.6 签到

- 使用 Redis BitMap 按用户、按月记录，`SETBIT` 返回值原子防重，重复签到返回 `40005`。
- 基础分 1 分；连续第 7/14/28 天分别奖励 10/20/40 分。
- Redis 写入不受数据库事务控制，极端情况下当天位已置但积分落库失败，用户当天无法再次签到（宁可少发，不可重复发）。

### 8.7 榜单

- 赛季总榜存于 Redis ZSet，member 为用户 id，score 为赛季累计积分。
- 每笔积分流水落库后同步累加 ZSet；每天 03:00 用积分流水全量重建当前赛季榜单，并通过 Redis 分布式锁避免多实例重复执行。
- 榜单昵称/头像通过用户服务内部接口补齐，失败时降级为 `用户{id}`，不影响榜单主体。

---

## 9. 已知差异

以下差异来自「网关配置 / 错误码定义 / 实体注释」与「当前 Controller 实现」之间的不一致，按源码事实记录：

1. **管理端积分接口不存在**：网关路由 `yuedong-points` 配置了 `/api/admin/points/**`，但 points 服务中没有对应的 `AdminPointsController` 或映射，访问会返回 404。本文档未列出不存在的接口。
2. **错误码 40003 未使用**：`ErrorCode.DAILY_POINTS_LIMIT` 已定义，但积分服务达到日上限时采用静默截断，不抛出该错误码。
3. **领券中心匿名访问差异**：`CouponService.available()` 支持未登录浏览（`received` 全为 false），但网关未把 `/api/user-coupons/**` 列入公开路径，实际必须登录。
4. **订单状态 3/4 未流转**：`3 已完成`、`4 已退款` 仅存在于状态说明与注释中，当前没有接口会把订单改为这两个状态。
5. **优惠券状态 1/2/4 未主动写入**：实体注释定义了 1 待发放、2 未开始、4 已结束，但当前服务只写入 3 发放中与 5 暂停；创建时默认 3。
6. **用户券状态 3 未主动写入**：查询支持按「3 已过期」筛选，但没有定时任务把过期券状态改为 3。
7. **内部接口不经网关**：`/internal/users` 没有网关路由，外部无法通过 8080 访问；仅供服务间 Feign 调用。
8. **`GET /api/user-coupons/available` 的可选登录行为**：由于网关前置鉴权，实际调用始终带用户身份，`received` 会按当前用户计算。
9. **Agent 健康检查**：Agent 自身 `/agent/health` 不要求用户身份，但网关未放行 `/agent/**`，经网关访问仍需 Bearer token。
10. **接口数量口径**：本文档统计 Spring 业务接口 44 个（含 1 个内部接口）；Agent 附录另有 13 个对外接口，二者合计 57 个。
