# 07 · 积分服务 points

## 1. 模块定位

`yuedong-points`（8083）是**积分账本 + 签到 + 赛季榜单**服务：

- 消费运动事件生成积分流水（加分/扣回）；
- 维护 Redis 日积分上限计数器（Lua 原子裁剪）；
- 每日签到（Redis BitMap）、连续签到阶梯奖励；
- 赛季总榜（Redis ZSet）、我的排名、榜单重建；
- 今日积分汇总与流水分页。

数据库：`yuedong_points`；缓存：Redis；消息：RabbitMQ 消费者。

## 2. 代码结构

```text
yuedong-points/src/main/java/com/yuedong/points/
├── PointsApplication.java
├── config/RabbitConfig.java
├── constants/RedisKeys.java
├── controller/{PointsController,SignController,BoardController,AdminPointsController,AdminSeasonController}.java
├── mq/PointsMqListener.java
├── service/{PointsService,SignService,BoardService,SeasonService}.java
├── util/SignBitUtils.java
├── mapper/...
└── domain/{dto,entity,vo}/
```

## 3. 数据模型

| 表 | 说明 | 关键约束 |
|---|---|---|
| `sport_points_record` | 积分流水（所有积分变动的唯一事实） | `uk_user_biz(user_id, biz_key)` |
| `sport_sign_record` | 签到审计记录 | `uk_user_date(user_id, sign_date)` |
| `sport_season` | 赛季定义（name/begin/end/status） | `uk_name` |
| `sport_board` | 榜单快照表（预留给后台/审计；实时榜以 Redis 为准） | — |

流水字段要点：`user_id`、`sport_record_id`、`sport_type`、`biz_key`、`points_type`、`points`、`season_id`、`biz_date`、`remark`。

## 4. PointsService（核心账本）

### 4.1 `handleCreated(SportRecordCreatedEvent)`

```text
校验 userId/recordId 非空
bizKey = "sport:{recordId}"，已存在同键流水 -> 直接返回（幂等）
bizDate = event.bizDate 或今天
season = seasonService.currentSeason()
rawPoints <= 0 -> 返回
ensureDailyCounter(totalKey)   // 用 DB 回填，防 TTL 过期重复用额度
ensureDailyCounter(typeKey)
actual = EVAL add_points.lua(keys=[totalKey,typeKey],
                             args=[rawPoints, dailyCap, dailyTotalCap])
actual <= 0 -> 日上限已满，返回
写流水 pointsType=1
  DuplicateKeyException -> 放弃（Redis 已扣，属可接受的少发）
boardService.increment(userId, actual, season.id)
```

关键设计：

- **日上限两层**：`dailyCap`（单运动类型，0 不限）与 `dailyTotalCap`（全类型，默认 100）。
- **原子性**：Lua 中完成「读 → 取剩余额度 → 累加 → 续期」，避免并发超额。
- **Redis 与 DB 非同一事务**：Redis 可能多扣（DB 插入失败时少发），但不会多发；这是刻意取舍。
- **bizDate 用运动发生日**，补投消息也能计入正确日期。

### 4.2 `handleInvalidated(SportRecordInvalidatedEvent)`

```text
原流水 = bizKey "sport:{recordId}"
无原始流水或 points<=0 -> 返回
adjustKey = "adjust:{recordId}"，已存在 -> 返回
写负数流水 pointsType=4，bizDate 沿用原流水
boardService.increment(userId, -original.points, original.seasonId)
```

扣回金额取「原流水实际得分」，不受当前规则或日上限影响。

### 4.3 `addSignPoints(userId, points, bizKey, bizDate)`

- 由 `SignService.sign()` 在同一事务内调用；
- bizKey = `sign:{yyyy-MM-dd}`，保证一天一笔；
- pointsType=2，`sportType=0`；
- 写流水后累加榜单。

### 4.4 `queryToday(userId)`

直接按 `biz_date = today` 汇总流水（含负数调整），不读 Redis，保证展示与账本一致：

```text
items = [
  {type:1, name:"运动积分", points:Σ, limit: dailyTotalCap},
  {type:2, name:"签到",     points:Σ, limit: 0},
  {type:4, name:"调整",     points:Σ, limit: 0}
]
total = Σ 所有类型
```

### 4.5 `queryPage(userId, query)`

按用户过滤，可选 `type`，`create_time` 倒序，`toVO` 隐藏 bizKey/seasonId/sportRecordId。

### 4.6 `ensureDailyCounter(...)`

- 先 `hasKey`，存在即返回；
- 否则按当日 `pointsType=1` 流水求和（可再按 sportType 过滤），`setIfAbsent` 写入，TTL 2 天；
- 目的：Redis key 丢失/切换实例后仍保留已用额度，防止「刷新上限」。

## 5. Lua 脚本 `add_points.lua`

位置：`yuedong-points/src/main/resources/lua/add_points.lua`。

```lua
-- KEYS[1] 当日全类型 key，KEYS[2] 当日单类型 key
-- ARGV[1] 原始积分，ARGV[2] 单类型上限（0=不限），ARGV[3] 全类型上限
读两个 key 当前值
按剩余额度裁剪：grant = min(raw, typeRemain, totalRemain)
grant <= 0 -> 返回 0
INCRBY 两个 key，并刷新过期时间
返回 grant
```

脚本在 Redis 单线程内执行，天然避免「先查后写」竞态。

## 6. SignService（签到）

- **BitMap key**：`yuedong:sign:{userId}:{yyyyMM}`，第 n 天占第 n-1 位（低位为月初）。
- **防重**：`SETBIT` 返回旧值，`true` 即今天已签到 → `40005 SIGN_DUPLICATE`。
- **连续天数**：`BITFIELD GET unsigned(今天日号)`，从低位起数连续 1（`SignBitUtils.continuousDays`）。
- **奖励阶梯**：7 天 +10、14 天 +20、28 天 +40；每日基础 1 分；合计写入流水（bizKey `sign:{date}`）。
- **落库**：写 `sport_sign_record`，唯一冲突忽略（Redis 已挡住重复）。
- **月历查询**：`BITFIELD GET unsigned(当月天数)` 一次读出整月位图，`SignBitUtils.signedDays` 解析。
- **一致性**：Redis 位先写入，若后续 DB 失败，当天无法再次签到（宁可少发，不可重复发）。

## 7. BoardService（赛季榜）

### 7.1 数据结构

- ZSet key：`yuedong:board:total:{seasonId}`，member=userId，score=赛季累计积分。

### 7.2 `query(BoardQuery)`

```text
season = getSeason(query.seasonId) // 空/0 -> 当前赛季
total = ZCARD
tuples = ZREVRANGE WITHSCORES [offset, offset+size-1]
批量调 UserClient.listByIds 补昵称/头像（失败降级「用户{id}」）
名次 = offset + 1 递增
若已登录：REVRANK + ZSCORE -> myRank/myPoints（未上榜为 0）
```

### 7.3 `myRank(seasonId)` / `seasons()`

- `myRank`：不查用户资料，只返回排名与积分；未登录返回空榜。
- `seasons()`：全部赛季按 id 倒序，供前端下拉。

### 7.4 `increment(userId, points, seasonId)`

- `ZINCRBY`；points 为负即扣回；score 可为负（当前设计允许），必要时可在展示层裁剪。

### 7.5 每日重建

```java
@Scheduled(cron = "0 0 3 * * ?")
rebuildCurrentSeason()
```

- 分布式锁：`yuedong:lock:board:rebuild`，`setIfAbsent` 5 分钟，finally 删除；
- 全量扫描当前赛季流水，按 userId 求和；
- 先写临时 key，删正式 key，`RENAME` 临时 → 正式；
- 已知窗口：删除与 rename 之间的增量会丢失，靠次日重建或重算修正。

## 8. SeasonService

| 方法 | 说明 |
|---|---|
| `currentSeason()` | status=1 且 id 最大；不存在则按自然月懒创建 `yyyy年MM月赛季` |
| `getSeason(id)` | id 为空/0 回退当前赛季；不存在 → 404 |
| `listSeasons()` / `listAll()` | 前端下拉 / 管理端全量 |
| `createSeason(dto)` | 校验日期，status=1，名称冲突 → 409 |
| `closeSeason(id)` | status=2，不影响历史流水与榜单 |
| `getByName(name)` | 精确查询，懒创建冲突时回查 |

懒创建并发安全由 `uk_name` 唯一索引兜底；冲突时按名称回查（另一事务未提交时可能返回 null，属已知边界）。

## 9. MQ 消费与拓扑

`PointsMqListener`：

| 队列 | routingKey | 方法 | 行为 |
|---|---|---|---|
| `yuedong.points.sport.created.queue` | `sport.record.created` | `handleCreated` | 加分 + 榜单 |
| `yuedong.points.sport.invalidated.queue` | `sport.record.invalidated` | `handleInvalidated` | 扣回 + 榜单 |

`RabbitConfig`（points）声明：

- Topic 交换机 `yuedong.sport.topic`（持久化）；
- 两个业务队列绑定对应 routingKey；
- DLX `yuedong.dlx.topic` + `yuedong.points.sport.created.dlq` / `.invalidated.dlq`；
- 业务队列参数：`x-dead-letter-exchange=yuedong.dlx.topic`、对应 routingKey；
- `Jackson2JsonMessageConverter`。

消费失败：AMQP 重试后 `default-requeue-rejected=false` → 死信；`handleCreated` 自身吞掉重复/上限情况，不抛异常。

## 10. 接口

### 10.1 用户端

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/points/today` | 今日积分汇总 |
| GET | `/api/points/records/page` | 我的积分流水 |
| POST | `/api/sign-records` | 签到 |
| GET | `/api/sign-records?month=yyyy-MM` | 签到日历 |
| GET | `/api/boards/total` | 赛季总榜（公开，登录带我的排名） |
| GET | `/api/boards/total/my-rank` | 我的排名 |
| GET | `/api/boards/seasons` | 赛季列表（公开） |

### 10.2 管理端

积分服务当前**没有 AdminPointsController**；网关虽配置了 `/api/admin/points/**`，但下游无对应实现，实际可用的管理端接口只有赛季：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/seasons` | 全部赛季 |
| POST | `/api/admin/seasons` | 新建赛季 |
| PUT | `/api/admin/seasons/{id}/close` | 关闭赛季 |

## 11. 配置

| 配置 | 说明 |
|---|---|
| `server.port` | 8083 |
| `spring.datasource.url` | `yuedong_points` |
| `spring.data.redis.*` | Redis 连接 |
| `spring.rabbitmq.*` | RabbitMQ 连接 |
| `yuedong.points.daily-total-cap` | 全类型日上限，默认 100 |
| `yuedong.internal.token` | 调 user 内部接口 |

## 12. 一致性与限制

1. Redis 计数与 DB 流水不在同一事务：DB 失败会少发，不会多发。
2. 榜单以 Redis ZSet 为实时源，可能丢数据；每日 03:00 重建，重建切换窗口有增量丢失风险。
3. 签到以 Redis 为事实源，DB 仅审计；Redis 数据丢失会导致签到状态丢失（无回填逻辑）。
4. `sport_board` 快照表当前未参与主链路读写。
