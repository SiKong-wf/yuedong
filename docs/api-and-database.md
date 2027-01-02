# 悦动（Yuedong）数据库、接口契约与核心业务流程

本文档汇总 Java 侧 **MySQL 四业务库二十表**设计、全平台 REST/Feign 接口契约及五大核心业务主流程；AI 运动教练独立库 `yuedong_coach`（14 表，Alembic 托管）与 `/agent/**` 接口详见 [ai-coach-v2.md](ai-coach-v2.md)（全平台合计 **5 库 34 表**）。

---

## 1. MySQL 四业务库二十表设计

SQL 脚本清单：
- 全量 20 表建表：[docs/sql/yuedong-schema.sql](sql/yuedong-schema.sql)
- 初始化演示种子数据：[docs/sql/phase2-seed.sql](sql/phase2-seed.sql)
- 存量老库升级：[docs/sql/upgrade-20261216.sql](sql/upgrade-20261216.sql)（15 表 → 19 表）、[docs/sql/upgrade-20261219.sql](sql/upgrade-20261219.sql)（新增 `user_season_points` 升至 20 表并删除流水表旧聚合索引）
- 运维只读账号授权（供 `yuedong-ops-mcp` 使用）：[docs/sql/ops-readonly.sql](sql/ops-readonly.sql)

按微服务严格物理分库、零数据库外键、唯一索引兜底幂等、高频聚合全部配备覆盖索引：

### （1）`yuedong_user`（1 表）
| 表名 | 核心字段与语义 | 主键与索引 |
|---|---|---|
| `yd_user` | `id`(雪花), `username`, `password`(BCrypt), `nickname`, `avatar`, `role`(`USER/ADMIN`), `status`(`0禁用/1启用`) | PK `(id)` · UK `uk_username` · IDX `idx_role_status` |

### （2）`yuedong_sport`（4 表）
| 表名 | 核心字段与语义 | 主键与索引 |
|---|---|---|
| `user_sport` | 用户自定义运动（每人上限 50 项）；名下有打卡记录时禁改名、删除自动退化为 `status=0` | PK `(id)` · UK `uk_user_name(user_id, name)` · IDX `idx_user_status` |
| `sport_record` | 运动打卡客观事实：`id`(雪花), `user_id`, `user_sport_id`, `duration_sec`(`1~21600`), `create_time`（不存积分） | PK `(id)` · IDX `idx_user_time` · IDX `idx_user_sport` |
| `sport_submission` | 打卡请求幂等台账：`user_id`, `request_id`, `record_id`, `user_sport_id`, `duration_sec`（记录删除后仍防网络重试复活） | PK `(user_id, request_id)` |
| `mq_outbox` | 事务发件箱：`event_id`, `exchange`, `routing_key`, `payload`, `status`(`0待发/3发送中/1已发/2失败`), `claim_token`(租约令牌), `retry_count`, `next_retry_at` | PK `(id)` · UK `uk_event` · IDX `idx_pending(status, id)` · IDX `idx_cleanup` |

### （3）`yuedong_points`（7 表）
| 表名 | 核心字段与语义 | 主键与索引 |
|---|---|---|
| `season_calendar` | 赛季懒创建串行锁哨兵表（单行 `id=1`），避免并发跨月重复创建赛季 | PK `(id)` |
| `board_refresh` | 榜单异步刷新补偿队列：`season_id`, `user_id`, `version`, `updated_at`（记录写库成功但更新 ZSet 失败的当前赛季用户） | PK `(season_id, user_id)` · IDX `idx_refresh(updated_at)` |
| `sport_season` | 赛季定义：`name`, `begin_date`, `end_date`, `status`(`0未开始/1进行中/2已结束`)；缺省按自然月懒创建 | PK `(id)` · UK `uk_name` · IDX `idx_date` |
| `user_season_points` | **用户赛季积分汇总表**：`season_id`, `user_id`, `points`(净积分), `update_time`；与账本同事务增量维护，替代大流水 `GROUP BY` 支撑毫秒级建榜与 Redis 降级查榜 | PK `(season_id, user_id)` · **覆盖索引** `idx_season_rank(season_id, points DESC, user_id ASC)` |
| `sport_points_record` | **不可变积分唯一账本**：`biz_key`(`sport:{id}/sign:{date}/adjust:{id}`), `points_type`(`1运动/2签到/3连续签到奖励/4冲正或0分墓碑`), `points`, `season_id`, `biz_date`（已移除旧 `idx_season_user_points` 降低写放大） | PK `(id)` · UK `uk_user_biz` · **覆盖索引** `idx_user_date_type_points` · IDX `idx_sport_record` |
| `sport_sign_record` | 每日签到持久化审计表（BitMap 回填与对账源，仅留当月，每日 04:20 分批清理历史） | PK `(id)` · UK `uk_user_date(user_id, sign_date)` · IDX `idx_sign_date` |
| `sport_board` | 历史赛季 Top 100 **不可变归档快照**（同分按 `user_id ASC` 决胜；归档后不再重写，也不再回查 `user_season_points`） | PK `(id)` · UK `uk_season_user` · IDX `idx_season_rank` |

### （4）`yuedong_product`（8 表）
| 表名 | 核心字段与语义 | 主键与索引 |
|---|---|---|
| `product_category` | 商品分类：`name`, `sort`, `status`(`0/1`) | PK `(id)` · IDX `idx_status_sort` |
| `product` | 商城商品：`id`(雪花), `category_id`, `name`, `price`(分), `stock`, `sold`, `cover_url`, `detail`, `status`；库存/销量仅允许原子条件 SQL 修改 | PK `(id)` · IDX `idx_category_status` · IDX `idx_status_create` |
| `coupon` | 优惠券模板：`discount_type`(`1立减分/2折扣1~99`), `total_num / issue_num / used_num`, `user_limit`, `issue_begin/end_time`, `term_days`(领取后有效天数), `status`(`1待发/2启用/3暂停/4结束`) | PK `(id)` · IDX `idx_status_issue` |
| `user_coupon` | 用户券背包：`id`(生产端预生成雪花), `user_id`, `coupon_id`, `term_begin/end_time`, `status`(`1未用/2已用/3过期`) | PK `(id)` · IDX `idx_user_status` · IDX `idx_coupon_id` |
| `seckill_product` | 独立秒杀库存池：`product_id`, `seckill_price`(分), `total_stock`, `available_stock`, `per_user_limit`, `start/end_time`, `status`(`0/1/2`) | PK `(id)` · IDX `idx_product_id` · IDX `idx_status_time` |
| `sport_order` | 订单主表：`id`(雪花), `order_no`(`YD+id`), `request_id`, `user_id`, `seckill_id`, `coupon_ids`, `total/discount/pay_amount`, `status`(`0待付/1已付/2取消`), `expire_at` | PK `(id)` · UK `uk_order_no` · UK `uk_request_id(user_id, request_id)` · IDX `idx_expiry(status, expire_at)` · IDX `idx_user_status` · IDX `idx_seckill_user` |
| `sport_order_item` | 订单商品快照：`order_id`, `product_id`, `product_name`, `product_cover`, `price`, `quantity`, `discount/real_amount` | PK `(id)` · IDX `idx_order_id` · IDX `idx_product_id` |
| `purchase_request` | 秒杀/领券终态与对账台账：`id`(雪花), `kind`(`SALE/COUPON`), `user_id`, `request_id`, `target_id`, `qty`, `state`(`READY/FAILED/CANCELLED`), `reason`, `dirty`（仅消费落库、失败兜底与取消单写入，热路径不写库） | PK `(id)` · UK `uk_purchase(kind, user_id, request_id)` · IDX `idx_pending` · IDX `idx_recover` · IDX `idx_dirty` |

---

## 2. Java 微服务对外与内部接口总表

前缀约定：对外业务接口统一经网关 `/api/**`（`StripPrefix=1` 转发）；内部 Feign 接口 `/internal/**` 仅内网直连。

### 用户与运动服务
| 方法 | 网关路径 | 鉴权 | 核心语义 |
|---|---|---|---|
| `POST` | `/api/auth/login` · `/api/auth/register` | PUBLIC | 登录（按用户名连续失败 5 次锁 10 分钟 + 网关 `login` 限流）/ 注册（BCrypt + `uk_username` 防重） |
| `GET/PATCH` | `/api/user/me` | USER | 读取 / 修改个人资料 |
| `POST` | `/api/user/me/avatar` · `/api/user/me/password` | USER | OSS 头像上传 / 改密（`afterCommit` 写吊销水位线作废旧 Token） |
| `GET/PUT` | `/api/admin/users/page` · `/{id}/status` · `/{id}/role` | ADMIN | 用户分页检索、封禁/启用（写吊销水位线）、调整角色 |
| `GET` | `/internal/users?ids=...` | INTERNAL | 裸返回 `List<UserBriefDTO>` 供榜单批量回填昵称头像 |
| `GET/POST/PUT/DELETE` | `/api/sport/my-types[/{id}][/enable]` | USER | 自定义运动列表、新增、修改（有记录禁改名）、删除/停用与恢复 |
| `POST/GET/DELETE` | `/api/sport/records[/page \| /{id}]` | USER | 运动打卡（同事务写 `mq_outbox`）、分页/详情、删除（发失效事件冲正） |
| `GET` | `/api/admin/records/page` | ADMIN | 管理端跨用户运动记录审计 |

### 积分、签到与赛季榜单服务
| 方法 | 网关路径 | 鉴权 | 核心语义 |
|---|---|---|---|
| `GET` | `/api/points/today` · `/api/points/records/page` · `/api/points/records/sport-points` | USER | 当日净积分汇总（覆盖索引）、账本分页、按运动记录 ID 批量反查得分 |
| `POST/GET` | `/api/sign-records` | USER | BitMap 原子防重签到（基础 1 分 + 连签 7/14/28 天阶梯奖）/ `BITFIELD` 查整月日历 |
| `GET` | `/api/boards/total` · `/total/my-rank` · `/seasons` | PUBLIC | 实时 ZSet 榜（故障降级 `user_season_points`）与归档赛季不可变 Top 100 快照查询 |
| `GET/POST/PUT` | `/api/admin/seasons[/{id}/close]` | ADMIN | 赛季列表、新建赛季、手动归档关闭（固化不可变 Top 100 并清旧 ZSet） |

### 商品、优惠券、秒杀与订单服务
| 方法 | 网关路径 | 鉴权 | 核心语义 |
|---|---|---|---|
| `GET` | `/api/products/categories` · `/page` · `/{id}` | PUBLIC | 多级缓存分类、逻辑过期列表切片、布隆防穿透 + 静动分离 + Pub/Sub 失效详情 |
| `GET/POST/PUT` | `/api/admin/products[/page \| /{id} \| /{id}/stock \| /{id}/status]` | ADMIN | 商品维护；普通编辑屏蔽 `stock/sold`，调库存走原子 SQL `PUT /{id}/stock?delta=±N` |
| `GET/POST` | `/api/user-coupons/available` · `/{id}/token` · `/{id}/receive[?requestId=...]` · `/receipts/{id}` · `/page` | USER | 零 DB 读领券中心（Pipeline 批读）、HMAC 防伪请求令牌签发（`pt1.*`）、纯 Redis `purchase_reserve.lua` 抢券发 MQ、回执轮询（`QUEUING/ISSUED/FAILED`）与我的券分页 |
| `GET/POST/PUT` | `/api/admin/coupons[/list \| /{id}/preheat\|issue\|reheat\|pause]` | ADMIN | 券模板全生命周期：独立预热、启用、校准重建、暂停下线（留 `received`） |
| `POST/GET` | `/api/orders` · `/{id}/pay` · `/{id}/cancel` · `/page` · `/{id}` | USER | 同步下单（幂等 + 原子扣库存 + `YD+id` 单号 + CAS 核销券）、CAS 支付与取消退库退券 |
| `GET/POST` | `/api/seckill/list` · `/{id}/token` · `/{id}/order` · `/orders/{orderId}/result` | PUBLIC/USER | 零 DB 读秒杀列表、HMAC 防伪请求令牌签发（`pt1.*`）、抢购（返回 `QUEUING`）与轮询结果（`CREATED / FAILED`） |
| `GET/POST/PUT` | `/api/admin/seckill[/list \| /{id}/publish\|reheat\|offline]` | ADMIN | 秒杀独立库存池创建、上架预热（`afterCommit`）、按有效单校准、下线清缓存 |

---

## 3. Java 侧五大核心业务主流程

1. **高并发秒杀全链路**：前端/AI 教练先调 `POST /api/seckill/{id}/token` 签发服务端 HMAC `pt1.*` 请求令牌（网络超时重试复用同一令牌，明确业务拒单时清理重签）→ 网关 2s 冷却锁 → JVM Caffeine 首次售罄时间戳挡板（命中时仅放行时间窗内验签通过的重试令牌查 Redis 幂等键，未签名/伪造/售罄后新请求全在内存拦截）→ `purchase_reserve.lua` 单次 RTT 原子完成幂等/限购/扣减/在途 `pending` 与回执登记（热路径零 MySQL、零活动行锁，缓存缺失 `-4` 经 `SingleFlight` 合并重建后重试一次）→ 带 Confirm 发 MQ（秒返 `QUEUING`）→ 消费端在活动行锁内 `PurchaseLedger.claim` + DB 二次限购校验 + 原子扣减 `available_stock` + 落单，提交后 `purchase_complete.lua` 清理在途并推进回执为 `READY`，同时投递 15 分钟 TTL 延迟关单队列；投递失败/死信/超时写入 `purchase_request(FAILED, dirty=1)`，由 `PurchaseRecovery` 经 `inventory_replace.lua` 按数据库绝对值并发安全校准库存。
2. **优惠券与普通下单闭环**：商品详情查询经 L1 Caffeine → Redisson 分布式布隆过滤器 + 60s 空值哨兵防穿透，库存回源走 `selectStockSnapshotById` + 单机 SingleFlight，改价/下架经 Redis Pub/Sub 广播跨节点 L1 失效；运营先 `preheat` 预热、到点 `issue` 切换状态；用户抢券先签发 `pt1.*` 令牌并与秒杀共用 `PurchaseLedger` 纯 Redis 原子热路径（`purchase_reserve.lua` 预扣 + 预生成 `userCouponId` 固化有效期发 MQ，消费端 `claim` 幂等落库后 `completeInCache`，失败/超时由 `PurchaseRecovery` 按绝对值校准）；普通下单同事务完成幂等检查、算券、原子扣商品库存、落单与 `status=1→2` CAS 核销；支付与取消均以 `status=0` CAS 互斥（支付严格校验 `expire_at > CURRENT_TIMESTAMP(3)`），超时未付单由每 5 分钟游标任务逐笔事务关单并 CAS 退券。
3. **运动打卡计分与乱序墓碑防护**：打卡/删除同事务写 `mq_outbox` → `OutboxTask` 每 2 秒在 `READ COMMITTED` 短事务内经 `FOR UPDATE SKIP LOCKED` 批量无阻塞认领后流水线发 MQ → `PointsService#handleCreated` 每满 600 秒计 1 分，经 `add_points.lua` 裁剪日上限（默认 100）后落不可变账本并同事务增量维护 `user_season_points` 与 `board_refresh`，`afterCommit` 按库净积分覆盖 `ZADD` 当前赛季榜（`1s` 定时任务 `flushBoardChanges` 补偿）；用户删除记录时，正常序写 `adjust:{id}` 负分冲正并在 `afterCommit` 执行 `HDEL` 释放当日额度；**若删除消息早于创建消息到达（乱序）**，直接写入 `sport:{id}` 0 分墓碑（`points_type=4`）占住唯一索引拦截迟到的加分消息。
4. **每日签到与凌晨对账**：MySQL `sport_sign_record` 唯一键（`user_id + sign_date`）防重并与签到积分（基础 1 分 + 精确命中阶梯奖 7 天 +10 / 14 天 +20 / 28 天 +40）同事务提交 → `afterCommit` 回写当月全部签到日到 Redis BitMap（次月 1 号 `06:00~08:00` 离散过期）→ 查询用 `BITFIELD GET u{days} 0` 一次取整月位图并检测残缺回源 → 每日 `03:20` 游标扫描当月签到表单向修补残缺 BitMap，每日 `04:20` 两段式主键分批清理早于本月 1 号的历史签到记录。
5. **赛季归档与 ZSet 容灾**：Redis 异常时写路径记 `dirtySeasons` 不回滚账本，读路径自动降级查询 `user_season_points` 覆盖索引 `idx_season_rank`（毫秒级响应）；恢复后加分布式锁扫汇总表写临时键再原子 `RENAME` 无闪烁替换；赛季结束时同事务固化前 100 名到 `sport_board` 不可变快照，提交后删除老赛季 ZSet（已归档赛季此后不再重写或回查 `user_season_points`）。
