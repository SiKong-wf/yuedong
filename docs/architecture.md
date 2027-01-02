# 悦动（Yuedong）系统架构、缓存与消息拓扑设计

本文档聚焦 Java Spring Cloud 微服务集群的网关治理、多级缓存、Lua 原子脚本、RabbitMQ 消息可靠性与后台定时任务设计；AI 运动教练（v2.1 无状态 MySQL+Redis 架构）请见 [ai-coach-v2.md](ai-coach-v2.md)。

---

## 1. 工程核心约定

1. **金额单位一律为「分（Integer）」**：商品原价、秒杀价、立减券面额、订单总额/优惠额/实付额全部使用整型「分」，杜绝浮点误差；折扣券以 `1~99` 表示折扣率（如 `80` 为 8 折，优惠额按 `total * (100 - value) / 100` 向下取整）。
2. **雪花主键与前端精度保护**：核心业务实体（`yd_user / sport_record / product / coupon / user_coupon / sport_order / seckill_product`）使用 MyBatis-Plus `assign_id` 64 位雪花 ID，VO 层通过 `@JsonSerialize(using = ToStringSerializer.class)` 序列化为字符串返回，规避 JS `Number.MAX_SAFE_INTEGER` 精度截断。
3. **统一响应与内部接口契约**：面向前端接口统一返回 `R<T>{code, msg, data}` 与 `PageDTO<T>{total, pages, list}`；内部 Feign 接口（如 `GET /internal/users`）裸返回 DTO 并强制校验 `X-Internal-Token`，且不在网关路由表中暴露。
4. **无状态身份透传**：下游微服务不解析 JWT，由 `yuedong-common` 的 `UserContextFilter` 读取网关注入的可信头 `X-User-Id / X-Username / X-User-Role` 绑定至 `ThreadLocal`，并在 `finally` 强制清理防串号。

---

## 2. 网关治理与安全防线（`yuedong-gateway :8080`）

网关关闭自动服务发现路由（`discovery.locator.enabled=false`），所有请求按 `Ordered` 顺序依次经过四道全局过滤器（身份优先，避免公司 NAT 同出口 IP 与 AI Agent 回调互相误伤）：

| 顺序 | 过滤器 | 范围 | 核心逻辑 |
|---|---|---|---|
| `-300` | `EdgeRateLimitFilter` | 除 `/actuator/**` 与 `OPTIONS` 外全部请求 | 边缘宽松防洪令牌桶（默认突发 200、40 req/s）；基于 `trusted-proxies` 从右向左解析可信 IP（未配代理时忽略客户端 `X-Forwarded-For` 防伪造）；支持 `edge-bypass-ips` 与 `X-Internal-Source-Token` 常量时间（`MessageDigest.isEqual`）验签豁免内网服务——内部源令牌要求**同时携带 `Authorization: Bearer`** 才放行（仍受 JWT 与用户级限流约束），且无论是否命中白名单均强制剥离该头防下游泄露。 |
| `-200` | `JwtAuthFilter` | 全部路由 | ① 入口无条件剥离客户端伪造的 `X-User-*` 头；② 校验 HS256 签名与过期时间；③ 查 `yuedong:auth:invalidAfter:{userId}` 校验毫秒签发戳 `iatMs` 是否被吊销；④ 校验 `/api/admin/**` 的 `ADMIN` 角色；⑤ 公开接口遇到缺失/过期/吊销 Token 自动降级为匿名请求放行。 |
| `-100` | `RateLimitFilter` | 除 `/actuator/**` 与 `OPTIONS` 外全部请求 | 身份优先分级 Redis Lua 令牌桶：已登录按 `user:{userId}`、匿名与登录/注册按可信 `ip:{clientIp}`；分 `login`（宽松 60/min）、`register`（严格 10/h）、`ai`（10/min + ZSet 最多 2 路并发流）、`poll`（轮询轻读池）、`read`、`api` 六组独立配额，并输出 `X-RateLimit-*` 与 `Retry-After` 响应头。 |
| `-50` | `SeckillRateLimitFilter` | `POST /api/seckill/{id}/order`<br>`POST /api/user-coupons/{id}/receive` | 在注入可信 `X-User-Id` 后，用 `SET NX EX 2` 实现「每用户每场秒杀 / 每张券 2 秒冷却防连点」，超限附带 `Retry-After` 响应头。 |

### 登录防爆破（按用户名失败锁定）与 Redis 水位线即时吊销
- **按用户名连续失败锁定（`LoginAttemptService`）**：`UserService#login` 在校验前检查 `yuedong:auth:login:lock:{username}`；密码错误/账号不存在/被禁用统一经 Lua 原子递增 `yuedong:auth:login:fail:{username}`，10 分钟内连续失败 5 次自动锁定该用户名 10 分钟（登录成功立即清零），兼顾公司 NAT 正常登录体验与防多 IP 撞库。
- **Redis 水位线即时吊销**：`UserService` 在以下 3 类敏感写操作**事务提交后（`afterCommit`）**写入 `yuedong:auth:invalidAfter:{userId}`（TTL 对齐 7 天 JWT 有效期）：
  - **修改密码 / 变更角色**：写入 `nowMs + 1`，此前旧 Token 因 `iatMs < invalidAfter` 立即失效，重新登录签发的新 Token 正常放行。
  - **禁用账号（`status=0`）**：写入 `Long.MAX_VALUE` 立即阻断所有在线请求；重新启用时覆盖为当前毫秒戳，历史旧 Token 继续作废。

---

## 3. 多级缓存架构与 Redis Key 总表

所有 `@Transactional` 写方法均遵循 **`afterCommit` 缓存同步原则**（`CacheEvictionSupport#afterCommit`），避免事务回滚导致缓存脏写或消费者读到未提交状态。`yuedong-product` 独立引入纯 `org.redisson:redisson` 装配 `RedissonClient`（仅用于分布式锁与布隆过滤器），让 `StringRedisTemplate` 保留原生 Lettuce 连接池以保障秒杀热路径吞吐。

| Redis Key / Channel 模板 | 类型 | TTL | 模块 | 核心用途与保护策略 |
|---|---|---|---|---|
| `yuedong:rate:edge:ip:{ip}` / `yuedong:rate:{group}:{dim}` | Hash | 动态 (≥60s) | Gateway | Lua 原子令牌桶（边缘防洪 + 身份优先 6 级业务配额） |
| `yuedong:rate:ai:conc:{dim}` | ZSet | 190s | Gateway | AI 教练单用户并发流槽位（滑动清理过期成员，默认上限 2） |
| `yuedong:rate:seckill:{uid}:{sid}` / `coupon:{uid}:{cid}` | String | 2s | Gateway | 秒杀下单与优惠券领取用户级防连点冷却锁 |
| `yuedong:auth:login:fail:{user}` / `lock:{user}` | String | 10m | User | 登录按用户名统计连续失败计数与临时锁定键 |
| `yuedong:auth:invalidAfter:{uid}` | String | 7d | User / Gateway | 改密、改角色、封禁即时吊销水位线 |
| `yuedong:sign:{uid}:{yyyyMM}` | BitMap | 次月 1 号 `06:00~08:00` 离散过期 | Points | 按月签到位图（`offset = day - 1`）；`BITFIELD` 一次取整月 + 凌晨游标对账，随机抖动错开零点抢签与集中淘汰 |
| `yuedong:points:daily:total:{date}:{uid}` | Hash | 2d | Points | 日上限运动积分账本（`field=recordId`, 哨兵 `_init=0`），Lua 裁剪 + 删记录 `HDEL` |
| `yuedong:board:total:v2:{seasonId}` | ZSet | 赛季期 | Points | 实时赛季榜；故障自动降级 `user_season_points` 覆盖索引 SQL 并记 `dirtySeasons`，重建写临时键原子 `RENAME` |
| `yuedong:product:categories:enabled` | String | 30m | Product | 启用分类列表，前置 Caffeine 30s |
| `yuedong:product:category:{cid}` | String | 物理 5m / 逻辑 45~75s | Product | 分类列表**逻辑过期缓存**（前置 Caffeine 5s），过期即返旧值 + Redisson 非阻塞锁异步重建 |
| `yuedong:bloom:product:active` / `building` / `id:*` | BloomFilter | 每周日双版本重建 | Product | 商品详情防穿透分布式布隆过滤器（1% 误判、启动异步预热、L1 命中跳过、异常 fail-open）+ 60s 空值哨兵 |
| `yuedong:product:detail:{pid}` / `stock:{pid}` | String | 30m+随机5m / 5s | Product | 商品详情**静动分离**；动态库存回源走 `selectStockSnapshotById` 轻查询 + 单机 `SingleFlight` |
| `yuedong:product:detail:evict` | Pub/Sub | — | Product | 跨节点 L1 失效广播（先清 L1 → 删 L2 → 发广播，自动忽略本机消息），消除紧急下架/改价 5s 滞后 |
| `yuedong:seckill:active:ids` / `info` / `stock` / `bought` | ZSet / String / Hash | `endTime+1d` | Product | 零 DB 读秒杀体系 + 本机 Caffeine 首次售罄时间戳挡板（`pt1.*` HMAC 令牌时间窗验签放行重试）+ `executePipelined` 批读已购数 |
| `yuedong:purchase:pending:{kind}:{tid}` / `receipt:{oid}` / `idem:{kind}:{uid}:{reqId}` | Hash / Hash / String | `>= 24h` | Product | 秒杀/领券纯 Redis 热路径在途台账、回执状态与请求幂等键，受理零 DB 读写与行锁 |
| `yuedong:coupon:active:ids` / `info` / `stock` / `received` | ZSet / String / Hash | `issueEnd+1d` | Product | 零 DB 读领券中心（同样具备首次售罄时间戳挡板 + `pt1.*` 验签）；`pause` 时刻意保留 `received` 防止恢复后突破限领 |
| `yuedong:coach:gen:{uid}:{cid}` / `dirty_users` / `dirty_ver:{uid}` / `worker:lock:{uid}` / `quota:*` / `pulse:{uid}` | String / ZSet | 200s / 7d / 70s / 48h / 3s | Coach | AI 教练无状态协调层（会话锁、增量脏用户队列、后台单用户锁与冷扫锁、日配额、3s 脉搏缓存；严禁缓存权威档案，前台 Fail-Open / 后台 Fail-Closed） |

### 核心 Lua 脚本与防伪令牌要点
- **`purchase_reserve.lua`**：统一秒杀与领券的纯 Redis 单次 RTT 原子受理脚本；一次性完成幂等校验（命中返 `2:<prevId>`、改活动/数量返 `-6`）、缓存缺失检测（`-4` 触发 SingleFlight 重建重试）、库存/限购校验（`-1`/`-2`/`-5`）、扣减与在途 `pending` + `receipt` 写入，零 MySQL 访问。
- **`PurchaseRequestTokenService`（HMAC-SHA256 `pt1.<tsBase36>.<nonce>.<sig>`）**：秒杀与领券售罄挡板记录首次售罄毫秒时间戳（`putIfAbsent`）；挡板命中时仅放行验签通过且签发时间落在 `[now - maxAgeMs, soldOutAtMs + clockSkewMs]` 内的重试令牌查 Redis 幂等键，未签名、过期、伪造或售罄后新发起的请求全部在 JVM 内存拦截。
- **`inventory_replace.lua`**：并发安全的库存绝对值重建脚本；在 Redis 单线程内剔除已终态（`READY`/`FAILED`/`CANCELLED`）的 `pending` 项，保留并叠加并发进入的在途预扣后覆盖库存与用户限购计数，避免重建与热路径预扣互相覆盖。
- **`purchase_complete.lua` / `purchase_fail_receipt.lua` / `purchase_sweep_pending.lua`**：分别负责消费端落库后清理在途与推进回执 `READY`、条件标记回执 `FAILED`（绝不覆盖 `READY`），以及定时扫描超时孤儿预扣触发绝对值校准。
- **`add_points.lua`**：`EXISTS` 为 0 返回 `-1` 强制 Java 先从数据库账本净值（`points_type IN (1, 4)`）回填 Hash；同一 `recordId` 重投直接返回原占位值防重复扣额度。

---

## 4. RabbitMQ 消息拓扑（3 大 Java 异步域）

全平台共 **7 个 Exchange、10 个持久化 Queue**，关闭无限重入队（`default-requeue-rejected=false`），全部配置显式 DLX：

| 消息域 | 主交换机 & RoutingKey | 业务 / 延迟队列 | 死信 / 到期目标 | 可靠性机制 |
|---|---|---|---|---|
| **运动计分域** | `yuedong.sport.topic` (`sport.record.created / invalidated`) | `yuedong.points.sport.created.queue`、`...invalidated.queue` | `yuedong.dlx.topic` → `...created.dlq / ...invalidated.dlq` | `mq_outbox` `FOR UPDATE SKIP LOCKED` 短事务批量认领 + 流水线 Confirm + `DlqHealthCheck` 监控 |
| **秒杀异步下单** | `yuedong.seckill.topic` (`seckill.order.create`) | `yuedong.seckill.order.queue` | `yuedong.seckill.dlx.topic` → `...order.dlq` | 热路径纯 Redis `purchase_reserve.lua` 受理（Channel 缓存 256、消费并发 4–8 / `prefetch=50`）；Confirm/Return/DLQ 写入 `purchase_request(FAILED, dirty=1)`，由 `PurchaseRecovery` 按 DB 绝对值重建校准 |
| **秒杀 15m 延迟关单** | `yuedong.seckill.topic` (`seckill.order.delay`) | `yuedong.seckill.order.delay.queue`（无消费者，TTL 900s） | `yuedong.seckill.close.topic` → `...order.close.queue` | 15 分钟到期 CAS 关闭 `status=0` 秒杀单，回补 DB 库存并标记 `purchase_request(CANCELLED, dirty=1)` 触发校准 |
| **优惠券异步发券** | `yuedong.coupon.topic` (`coupon.receive`) | `yuedong.coupon.receive.queue` | `yuedong.coupon.dlx.topic` → `...receive.dlq` | 热路径纯 Redis `purchase_reserve.lua` 受理并预分配雪花 ID；消费端 `PurchaseLedger.claim` 幂等落库，失败进 DLQ 触发 `PurchaseRecovery` 绝对值校准 |

---

## 5. 全平台后台定时任务与健康探针

| 服务 | 任务方法 | 调度周期 | 并发控制 | 职责 |
|---|---|---|---|---|
| `yuedong-sport` | `OutboxTask#relay` | 每 `2s` | `READ COMMITTED` 短事务 `FOR UPDATE SKIP LOCKED` + `claim_token` 校验 | 回收超时租约，批量无阻塞认领后立即放锁，异步分发并共享 5s 窗口收集 Confirm 后单条 SQL 批量置已发 |
| `yuedong-sport` | `OutboxTask#cleanup` | 每日 `05:00` | 分批删 (`limit 1000`) | 清理 7 天前已发记录，巡检 `status=2` 彻底失败行告警 |
| `yuedong-sport` | `OutboxHealthCheck#check` | 每 `10m`（`0 */10 * * * ?`） | 只读巡检（无锁） | 监控 `mq_outbox` 最老待发滞留时长（>120s）与当日失败数，整点输出存活心跳 |
| `yuedong-points` | `DlqHealthCheck#check` | 每 `10m`（`:05` 错峰） | 只读巡检（无锁） | 巡检运动计分两个死信队列积压（非 0 即告警），每小时 `:05` 输出存活心跳 |
| `yuedong-points` | `BoardService#flushBoardChanges` | 每 `1s` | `RedisLock` + 版本 `acknowledge` | 消费 `board_refresh` 待刷新项，按库净积分覆盖 `ZADD` 补偿同步失败的榜单变更 |
| `yuedong-points` | `BoardService#rebuildCurrentSeason` | 每日 `03:00` | `RedisLock (5m)` | 扫 `user_season_points` 主键核对并原子 `RENAME` 重建当前赛季榜 |
| `yuedong-points` | `SignReconcileService#reconcileDaily` | 每日 `03:20` | `RedisLock (10m)` | 游标扫描当月签到审计表，单向修补残缺 BitMap |
| `yuedong-points` | `BoardArchiveService#archiveEndedSeasons` | 每日 `03:40` | `RedisLock (10m)` | 固化已结束赛季 Top 100 为不可变 `sport_board` 快照，关闭赛季并删旧 ZSet |
| `yuedong-points` | `SignRecordCleanupService#cleanupDaily` | 每日 `04:20` | `RedisLock (10m)` + 两段式主键分批删 | 幂等清理早于本月 1 号的 `sport_sign_record`，控制热表在单月体量以内 |
| `yuedong-product` | `PurchaseRecovery#recover` | 每 `1s` | 活动行锁（仅隔离消费/取消，不阻塞热路径） | 扫描超时在途 `pending`（>2m）与 `purchase_request.dirty=1`，经 `inventory_replace.lua` 按数据库绝对值并发安全校准秒杀/优惠券库存 |
| `yuedong-product` | `SeckillService#closeExpiredActivities` | 每 `60s` | CAS (`1→2`) | 自动下线已过 `end_time` 秒杀活动并清缓存 |
| `yuedong-product` | `CouponService#closeExpiredCoupons` | 每 `60s` | CAS (`2→4`) | 下线过期券模板并批量推进过期用户券为 `status=3` |
| `yuedong-product` | `OrderService#cancelTimeoutOrders` | 每 `5m` | 游标 + 单笔事务 + CAS | 兜底取消满 30 分钟未支付订单，退库存与 CAS 退券 |
| `yuedong-product` | `ProductBloomFilterService#rebuildWeekly` | 每周日 `03:00` | `Redisson` 分布式锁 | 双版本构建并原子切换商品详情布隆过滤器，清理旧版本防误判率膨胀 |
| `yuedong-coach` | `lifecycle.lifecycle_worker_loop` | 每 `300s` 脏队列 + `30m` 扫漏 + 每日冷扫 | Redis 分布式锁 + `Semaphore(4)` + 单用户 60s 熔断 | 增量消费 Redis 脏用户执行两阶段 Map-Reduce 记忆整理，定期扫漏补齐与低峰分批冷扫退休/清理 |

健康探针接口：
- Java 各微服务仅暴露 Spring Boot Actuator `GET /actuator/health` 与 `/actuator/info`（关闭其余敏感端点）；
- `yuedong-coach` 提供 `GET /agent/health`（`draining=True` 或 MySQL 不可用时返 `503`）与零 Token 开场脉搏 `GET /agent/pulse`。
