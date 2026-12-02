# 08 · 商品服务 product

## 1. 模块定位

`yuedong-product`（8084）负责轻电商域：

- 商品分类、商品分页/详情、后台商品维护与上下架；
- 优惠券模板、领券中心、领券、我的优惠券、后台发券/暂停、优惠试算；
- 订单创建、模拟支付、取消、超时关单、订单查询。

数据库：`yuedong_product`；Redis 用于分类缓存、分类商品列表缓存与领券短锁，Redisson 用于商品列表缓存重建分布式锁。

## 2. 代码结构

```text
yuedong-product/src/main/java/com/yuedong/product/
├── ProductApplication.java
├── controller/
│   ├── ProductController.java
│   ├── UserCouponController.java
│   ├── OrderController.java
│   ├── AdminProductController.java
│   └── AdminCouponController.java
├── config/{MybatisPlusConfig,CacheRebuildConfig}.java
├── service/{ProductService,ProductListCacheService,CacheEvictionSupport,CouponService,OrderService}.java
├── mapper/{ProductMapper,CouponMapper,UserCouponMapper,SportOrderMapper,SportOrderItemMapper}.java
└── domain/{dto,entity,vo}/
```

## 3. 数据模型

| 表 | 说明 | 关键约束 |
|---|---|---|
| `product_category` | 分类（name/sort/status） | — |
| `product` | 商品（category_id/name/cover_url/price/stock/sales/status） | — |
| `coupon` | 券模板（discount_type/value/threshold/total/issue/used/user_limit/term/status） | — |
| `user_coupon` | 用户券（user_id/coupon_id/request_id/状态/有效期） | `uk_request_id` |
| `sport_order` | 订单（order_no/request_id/user_id/金额/状态/coupon_ids） | `uk_order_no`、`uk_request_id` |
| `sport_order_item` | 订单明细（商品快照/数量/金额） | — |

状态：

- `product.status`：1 上架 / 0 下架。
- `coupon.status`：1 待发放 / 2 未开始 / 3 发放中 / 4 已结束 / 5 暂停（领券只认 3）。
- `user_coupon.status`：1 未使用 / 2 已使用 / 3 已过期。
- `sport_order.status`：0 待支付 / 1 已支付 / 2 已取消（3 已完成、4 已退款为表结构预留）。

## 4. ProductService

| 方法 | 说明 |
|---|---|
| `categories()` | 启用分类，按 sort 升序；String JSON 缓存 30 分钟，Redis 异常回源 MySQL |
| `page(query)` | 前台分类无关键词查询走分类全量商品缓存并内存分页；其他查询走 MySQL |
| `detail(id)` | 仅上架商品可见，否则 404 |
| `adminPage(query)` | 全量商品（含下架），可按状态/分类/关键词 |
| `save(dto)` | 新增商品，默认销量 0、状态 1 |
| `update(id, dto)` | 覆盖可编辑字段 |
| `changeStatus(id, status)` | 上下架 |
| `evictCategoryCache()` | 删除启用分类缓存，供后续分类写路径在事务提交后调用 |

`ProductListCacheService` 使用 `yuedong:product:category:{categoryId}` 缓存分类全量上架商品，逻辑过期 45～75 秒、物理 TTL 5 分钟；逻辑过期后返回旧值并提交异步重建，Redisson `RLock` 保证多 JVM 下只有一个重建任务。商品新增、编辑、上下架、换分类以及订单库存变化在事务提交后删除对应分类缓存。

> 商品详情、列表均为公开接口（网关白名单 `GET /api/products/**`）。

## 5. CouponService

### 5.1 查询

| 方法 | 说明 |
|---|---|
| `available()` | 领券中心：status=3 且在发放窗口内；登录时批量统计已领数量，返回 `received/available` |
| `myCoupons(query)` | 我的券分页；先分页查 user_coupon，再 `listByIds` 批量取模板回填 |
| `calculateDiscount(coupon, total)` | 优惠试算（下单时调用） |

### 5.2 领券 `receive(couponId)`（写路径核心）

并发控制三层：

```text
1) Redis SET NX 锁  yuedong:lock:coupon:receive:{couponId}:{userId}  (5s)
2) CouponMapper.incrIssueNum(couponId) 条件更新占名额（status=3 且 issue_num < total_num）
3) user_coupon.request_id 唯一索引兜底，防重复落库
```

细节：

- 锁粒度「券 + 用户」，不阻塞其他用户抢券；
- 事务提交后才释放 Redis 锁（`afterCompletion`），避免并发读到未提交计数；
- 每人限领校验在占名额前完成（弱一致，最强兜底仍是名额条件更新）；
- 有效期：模板给定固定有效期则用固定值，否则「领取时间 + termDays（默认 30 天）」；
- 失败码：锁冲突 `SERVER_BUSY`，超出限领/已领完 `CONFLICT`。

### 5.3 优惠计算

支持两种券：

| discount_type | 规则 |
|---|---|
| 1 每满减 | `(total / max(threshold,1)) * discountValue` |
| 2 折扣 | `discountValue` 为折扣率（如 80 表示 8 折）：`total * (100 - value) / 100` |
| 3 无门槛立减 | 直接减 `discountValue` |
| 4 满减 | 减 `discountValue`（需先满足 threshold） |

所有类型最终受 `maxDiscountAmount` 上限约束（0 表示不限），且结果夹在 `[0, total]`。

`calculateDiscount(coupon, total)` 在下单流程中被 `OrderService` 调用，前端下单页可复用同一套规则做本地预估。

### 5.4 后台维护

| 方法 | 说明 |
|---|---|
| `listAll()` | 全部券模板（按创建时间倒序） |
| `createCoupon(dto)` | 新建券模板，issueNum/usedNum 置 0 |
| `issue(id)` | 开始发放：status → 3，发放开始时间为空则补当前时间 |
| `pause(id)` | 暂停发放：status → 5，已领取的券不受影响 |

## 6. OrderService

### 6.1 状态机

```text
0 待支付 --pay--> 1 已支付（终态）
0 待支付 --cancel / 超时--> 2 已取消
3 已完成 / 4 已退款：表结构预留，当前代码未使用
```

所有状态变更都要求原状态为 0（条件更新），保证库存回补与退券最多执行一次。

### 6.2 `create(OrderCreateDTO)`

```text
requireUser()
幂等：按 (userId, requestId) 查已有订单，命中直接返回
校验商品存在且上架
quantity 缺省 1，total = price * quantity
若带 userCouponId：
  校验归属/状态=1/有效期
  取券模板，discount = calculateDiscount(coupon, total)
扣库存：productMapper.decrStock(id, quantity)
  返回 0 -> 409 库存不足
payAmount = max(total - discount, 0)
写订单（status=0，orderNo=YD+时间戳+4随机）
写订单明细（商品快照）
核销用户券：状态 1 -> 2，记录 usedTime；券模板 used_num + 1
```

事务：整个方法 `@Transactional`，任一步异常整体回滚（含已扣库存）。

### 6.3 `pay(orderId)`

- 仅本人、仅 status=0；
- 模拟支付：条件更新 0 → 1，写支付时间；
- 已支付重复调用按幂等返回成功/或冲突（以实现为准）。

### 6.4 `cancel(orderId)`

- 仅本人；已是 2 直接返回（幂等）；非 0 → 409；
- `cancelInternal`：条件更新 0 → 2，回补库存/销量，退还用户券（2 → 1）并回退券模板核销数；
- 退券失败只记告警，不阻断关单。

### 6.5 `cancelTimeoutOrders()`

```java
@Scheduled(fixedDelay = 300_000) // 每 5 分钟
```

- 取 status=0 且创建时间早于「当前 - 30 分钟」的订单，最多 100 条；
- 逐单 `cancelInternal`，单笔失败只记日志。

### 6.6 查询

| 方法 | 说明 |
|---|---|
| `pageMyOrders(query)` | 本人订单分页，可按状态过滤 |
| `detail(id)` | 本人订单详情（订单 + 明细） |

## 7. 接口

### 7.1 用户端（经网关，需登录）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/user-coupons/available` | 领券中心（可匿名） |
| POST | `/api/user-coupons/{couponId}/receive` | 领券 |
| GET | `/api/user-coupons/page` | 我的优惠券 |
| POST | `/api/orders` | 创建订单（优惠试算在下单时完成，无独立 preview 接口） |
| POST | `/api/orders/{id}/pay` | 模拟支付 |
| POST | `/api/orders/{id}/cancel` | 取消订单 |
| GET | `/api/orders/page` | 我的订单 |
| GET | `/api/orders/{id}` | 订单详情 |

### 7.2 公开

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/products/categories` | 分类 |
| GET | `/api/products/page` | 商品分页 |
| GET | `/api/products/{id}` | 商品详情 |

### 7.3 管理端（需 ADMIN）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/products/page` | 全量商品 |
| POST | `/api/admin/products` | 新增 |
| PUT | `/api/admin/products/{id}` | 修改 |
| PUT | `/api/admin/products/{id}/status` | 上下架 |
| GET | `/api/admin/coupons/list` | 全部券模板（按创建时间倒序，无分页） |
| POST | `/api/admin/coupons` | 新建券 |
| PUT | `/api/admin/coupons/{id}/issue` | 开始发放（status → 3） |
| PUT | `/api/admin/coupons/{id}/pause` | 暂停发放（status → 5） |

## 8. 配置

| 配置 | 说明 |
|---|---|
| `server.port` | 8084 |
| `spring.datasource.url` | `yuedong_product` |
| `spring.data.redis.*` | 领券锁 |
| `mybatis-plus...id-type` | `assign_id` |

## 9. 已知限制

1. `cancelInternal` 未检查状态更新影响行数，并发取消同一订单理论上可能重复回补库存。
2. 领券的「每人限领」是先查后写，极端并发下可能超过 limit（名额条件更新只能防超发，不能防超领）。
3. 支付是模拟实现，无真实支付回调/对账。
4. 下单与积分无联动（当前积分不能在商城直接抵扣，优惠只走优惠券）。
