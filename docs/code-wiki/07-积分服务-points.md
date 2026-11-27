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
├── controller/{PointsController,SignController,BoardController,AdminSeasonController}.java
├── mq/PointsMqListener.java
├── service/{PointsService,SignService,SignReconcileService,SignRecordCleanupService,BoardService,BoardArchiveService,SeasonService}.java
├── task/DlqHealthCheck.java
├── util/SignBitUtils.java
├── mapper/...
└── domain/{dto,entity,vo}/
```

## 3. 数据模型

| 表 | 说明 | 关键约束 |
|---|---|---|
| `sport_points_record` | 积分流水（所有积分变动的唯一事实） | `uk_user_biz(user_id, biz_key)` |
| `sport_sign_record` | 签到记录（只记「谁在哪天签了」，供位图重建与审计） | `uk_user_date(user_id, sign_date)` |
| `sport_season` | 赛季定义（name/begin/end/status） | `uk_name` |
| `sport_board` | 赛季榜单归档（**只存前 100 名**，赛季结束写入） | `uk_season_user` |

流水字段要点：`user_id`、`sport_record_id`、`user_sport_id`、`biz_key`、`points_type`、`points`、`season_id`、`biz_date`。
简化后已无 `sport_type` 与 `remark` 字段。

签到表只有 `user_id + sign_date + create_time`：连续天数可由日期序列重算，签到积分以流水（`biz_key = sign:{date}`）为唯一事实，
两者都不再落库。**表按月清理，只保留当月**（见 §6.2）。已有环境执行 `docs/sql/patch-simplify-sign-record.sql`
删除旧列与冗余索引（旧列带默认值，未迁移时新代码也能正常插入）。

## 4. PointsService（核心账本）

### 4.1 `handleCreated(SportRecordCreatedEvent)`

```text
校验 userId/recordId 非空
bizKey = "sport:{recordId}"，已存在同键流水 -> 直接返回（幂等）
duration <= 0 -> 返回
rawPoints = floor(durationSec / 600) * pointsPer10Min
rawPoints <= 0 -> 返回（不足 10 分钟不计分）
bizDate = event.bizDate 或今天
season = seasonService.currentSeason()
totalKey = yuedong:points:daily:total:{bizDate}:{userId}
actual = EVAL add_points.lua(keys=[totalKey], args=[rawPoints, sportDailyCap])
  actual == -1（key 不存在）-> 查 DB 回填计数 -> 重试一次 EVAL
  actual <= 0 -> 日上限已满，返回（只记日志，不抛错）
写流水 pointsType=1
  DuplicateKeyException -> 放弃（Redis 已扣，属可接受的少发）
boardService.increment(userId, actual, season.id)
```

关键设计：

- **日上限只有一层**：全部运动合计 `yuedong.points.sport.daily-cap`（默认 100），不区分运动类型。
- **计分不区分运动类型**：统一「每满 10 分钟 1 分」，由 `points-per-10min`（默认 1）控制。
- **单次往返完成判定**：存在性检查、裁剪、累加都在同一个 Lua 里，常规路径只有 1 次 Redis 调用；
  `-1` 是脚本约定的哨兵值，表示计数 key 缺失需要回填，不可能与正常返回值冲突。
- **原子性**：Lua 中完成「读 → 取剩余额度 → 累加 → 续期」，避免并发超额。
- **Redis 与 DB 非同一事务**：Redis 可能多扣（DB 插入失败时少发），但不会多发；这是刻意取舍。
- **bizDate 用事件携带的提交日**，补投/延迟消息也能计入正确日期。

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
- pointsType=2（基础分与连续奖励合并为一笔，不再写 type=3）；
- **不执行任何日上限**，签到积分全部入账；
- 写流水后累加榜单。

### 4.4 `queryToday(userId)`

直接按 `biz_date = today` 汇总流水（含负数调整），不读 Redis，保证展示与账本一致。
聚合下推到 SQL：`SELECT points_type, SUM(points) ... GROUP BY points_type`，最多返回 3 行，
走覆盖索引 `idx_user_date_type_points(user_id, biz_date, points_type, points)`，无回表。

返回结构：

```text
items = [
  {type:1, name:"运动积分", points:Σ, limit: sportDailyCap},  // 默认 100
  {type:2, name:"签到",     points:Σ, limit: 0},              // 0 = 不限
  {type:4, name:"调整",     points:Σ, limit: 0}
]
total = Σ 所有类型
```

`limit = 0` 表示该类型不设上限、前端不展示进度条；当前只有运动积分有值。

### 4.5 `queryPage(userId, query)`

按用户过滤，可选 `type`，`create_time` 倒序，`toVO` 隐藏 bizKey/seasonId/sportRecordId。

### 4.6 `ensureDailyCounter(...)`

- 仅在 Lua 返回 `-1`（计数 key 不存在）时被调用，因此不再做 `hasKey` 预检；
- 按当日 `pointsType=1` 流水求和，`setIfAbsent` 写入，TTL 2 天；
- 目的：Redis key 丢失/切换实例后仍保留已用额度，防止「刷新上限」。

## 5. Lua 脚本 `add_points.lua`

位置：`yuedong-points/src/main/resources/lua/add_points.lua`。

```lua
-- KEYS[1] 当日运动积分 key：yuedong:points:daily:total:{yyyy-MM-dd}:{userId}
-- ARGV[1] 原始积分，ARGV[2] 每日上限（0=不限）
raw <= 0 -> 返回 0
EXISTS key == 0 -> 返回 -1（哨兵，表示需要回填，本次不扣额度）
读 key 当前值
按剩余额度裁剪：grant = min(raw, cap - current)
grant <= 0 -> 返回 0
INCRBY key，并 EXPIRE 172800
返回 grant
```

脚本在 Redis 单线程内执行，天然避免「先查后写」竞态。

## 6. SignService（签到）

- **BitMap key**：`yuedong:sign:{userId}:{yyyyMM}`，第 n 天占第 n-1 位（低位为月初）。
- **防重**：`SETBIT` 返回旧值，`true` 即今天已签到 → `40005 SIGN_DUPLICATE`。
- **连续天数（入账口径）**：`BITFIELD GET unsigned(今天日号)`，从低位起数连续 1（`SignBitUtils.continuousDays`）。
- **连续天数（展示口径）**：`query()` 用 `continuousDaysEndingAtLastSign`——先跳过月末未签的 0 位再数连续 1，
  今天未签时展示「截至最后一次签到」的天数；**不再读签到表**，日历与连续天数同源。
- **奖励阶梯**：7 天 +10、14 天 +20、28 天 +40；每日基础 1 分；合计写入流水（bizKey `sign:{date}`）。
- **落库**：只写 `user_id + sign_date`（连续天数可重算、积分以流水为准，均不落库），唯一冲突忽略（Redis 已挡住重复）。
- **月历查询**：`BITFIELD GET unsigned(当月天数)` 一次读出整月位图，`SignBitUtils.signedDays` 解析。
- **连续性只在当月内计算**：`countSignDays` 读的是当月 key，跨月后连续天数从 1 重新开始，
  想拿到 28 天奖励必须在同一自然月内从 1 号起一天不漏。
- **奖励按天数精确匹配**：`switch(signDays)` 只命中 7 / 14 / 28，漏签后连续天数归 1，奖励不补发也不重复发。
- **签到无积分上限**：`sign()` 不读任何 cap，每天 1 分 + 阶梯奖励全部入账。
- **TTL**：签到成功后续期 40 天（当月 + 跨月缓冲），与签到表的按月清理策略对齐。`SETBIT` 本身不会设置过期，必须显式 `EXPIRE`。
- **兜底回填**：`query()` 发现当月 key 不存在时，从 `sport_sign_record` 逐日 `SETBIT` 重建并设置 TTL，回填后打 info 日志。
  签到表因此只承担「审计 + Redis 丢失后的兜底」，不参与正常展示。
- **一致性**：Redis 位先写入，若后续 DB 失败，当天无法再次签到（宁可少发，不可重复发）。

### 6.1 对账任务（SignReconcileService）

| 项 | 说明 |
|---|---|
| 触发 | `@Scheduled(cron = "0 20 3 * * ?")`，与榜单重建 03:00 错开 |
| 分布式锁 | `yuedong:lock:sign:reconcile`，经 `RedisLock` 获取：`SET NX` + 10 分钟，释放时 Lua 校验 token |
| 扫描窗口 | **仅当月**（1 号至月末），按主键游标分批（1000 行/批）；签到表本身也只保留当月，无需回溯历史 |
| 修复方向 | **单向**：只补「表有、位图缺」。位图有而表无说明落库失败，位图是业务事实，不回写表，仅记日志 |
| 补位后 | 重新 `EXPIRE`，防止对账产生永久键 |
| 日志 | 有差异打 `warn` 并给出扫描数/修复 key 数/补位数；无差异打 `info` |

为什么需要它：`query()` 的按需回填只覆盖「整个 key 不存在」。Redis 被清空后用户再签一天，key 会被重建、
只含最新一天，属于「key 存在但内容残缺」，按需回填不会触发——这个缺口由定时对账补上。

两个任务的差异：榜单重建是**全量覆盖**（先算临时 key 再 rename），签到对账是**增量补位**（只写缺失的位），因此后者可以反复执行且开销很小。

### 6.2 清理任务（SignRecordCleanupService）

| 项 | 说明 |
|---|---|
| 触发 | `@Scheduled(cron = "0 0 4 1 * ?")`，每月 1 号 04:00，排在 03:00 重建、03:20 对账之后 |
| 分布式锁 | `yuedong:lock:sign:cleanup`，经 `RedisLock` 获取：`SET NX` + 10 分钟，释放时 Lua 校验 token |
| 删除条件 | `sign_date < 本月 1 号`，只保留当月；条件幂等，重复执行不会删到当月数据 |
| 分批 | `DELETE ... LIMIT 1000` 循环，避免大事务与主从延迟 |
| 索引依赖 | `idx_sign_date(sign_date)`。删除条件只有 `sign_date`，以 `user_id` 开头的 `uk_user_date` 用不上，缺索引会退化为全表扫描 |
| 与位图的关系 | 表只留当月，位图保留 40 天，两者都按「当月」生命周期管理 |

为什么可以清：前端只展示当月签到；历史「哪天签了到」在 `sport_points_record` 的签到流水里永久保留
（`points_type=2`、`biz_key=sign:{date}`），本表不是唯一事实来源。

代价：`GET /api/sign-records?month=上月` 在清理后只能依赖位图（40 天内有效），更早月份会返回空日历。
前端固定查当月，不受影响。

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

- 分布式锁：`yuedong:lock:board:rebuild`，经 `RedisLock` 获取（`SET NX` + token + Lua 释放），TTL 5 分钟；
- **数据库侧聚合**：`SELECT user_id, SUM(points) FROM sport_points_record WHERE season_id = ?
  GROUP BY user_id HAVING SUM(points) <> 0`，只返回「每人一行」，不把流水明细读进 JVM；
  依赖**覆盖索引** `idx_season_user_points(season_id, user_id, points)`——只建两列会因回表取 points 而更慢；
- **批量写**：`ZADD tempKey <全部成员>` 一次往返写完，不再按用户逐个 `ZINCRBY`；
- 先写临时 key，删正式 key，`RENAME` 临时 → 正式；
- 已知窗口：删除与 rename 之间的增量会丢失，靠次日重建修正；**赛季最后一次重建**丢掉的那部分则永久缺失。
- 实时链路仍是「写一笔流水 → `ZINCRBY` 一次」，重建只负责纠偏，不承担日常更新。

#### 死信巡检（`DlqHealthCheck`）

- 每 10 分钟（错开整点 5 分钟）查 `yuedong.points.sport.*.dlq` 的 `message_count`，**任一非 0 即打 error**。
- 死信队列没有任何消费者，消息进去后永远躺着；每条死信都对应一笔未入账的积分，且系统不会报任何错。
- 队列不存在时返回 0 并 warn，避免把「未声明的队列」误判成「空的队列」。
- 只告警不自动重放：死信说明消息内容或消费逻辑有问题，自动重放会立即再失败并回到死信，形成循环。

#### 关于锁（`support/RedisLock`）

三个定时任务共用同一个实现：`SET key <uuid> NX EX ttl` 抢占，释放时用 `lua/unlock.lua` 比对 token 再删。

- **TTL 是「进程崩溃后自动解锁」的兜底，不是任务执行上限**。Redis 的 key 过期不会中断正在执行的线程，
  所以卡死的任务不会因为锁到期而停止——它只会在锁被别的实例抢走后变成「两个实例同时跑」。
  超时保护必须由任务自己负责（SQL 执行时间上限、分批循环里检查耗时）。
- **释放必须校验持有者**。若 A 跑太久导致锁过期、B 已拿到锁，A 结束时无条件 `DEL` 会删掉 B 的锁，
  第三个实例随即可以进入。`unlock.lua` 在 `GET == token` 时才删除，正是为了堵这个口子。
- **不需要看门狗**：任务正常耗时远小于 TTL（重建 <1 秒 vs 5 分钟），出现「正常但超时」的概率几乎为零；
  真超时说明任务已异常，应当失败而不是续命。

### 7.6 赛季归档（BoardArchiveService）

| 项 | 说明 |
|---|---|
| 触发 | 每日 03:40（`0 40 3 * * ?`），扫「`status=1` 且 `end_date < 今天`」的赛季 |
| 动作 | 归档前 100 名 → 写入 `sport_board` → 赛季置为已结束（2），同一事务 |
| 锁 | `yuedong:lock:board:archive`，经 `RedisLock` 获取，TTL 10 分钟 |
| 手动入口 | `SeasonService#closeSeason` 同样走归档；已结束的赛季重复关闭直接返回 |
| 排序 | `ORDER BY SUM(points) DESC, user_id ASC`，同分按 userId 升序，结果可复现 |
| 幂等 | 先 `DELETE WHERE season_id` 再批量插入，`uk_season_user` 再兜一层 |

**为什么只存前 100**：全量排名可由流水随时重算（`SUM(points) GROUP BY user_id`），归档的价值是「查得快 + 不怕 Redis 丢」，
而用户真正会看的只有头部这一段；全量写库的成本是「每赛季用户数 × 行数」，随规模线性增长。

**为什么按流水聚合而不是导出 ZSet**：ZSet 可能已丢失或与账本不一致；以流水为准，归档结果天然与账本对得上。
同分排序也不能沿用 ZSet 的 member 字典序（"100" 会排在 "99" 前），必须显式指定 `user_id ASC`。

**为什么用 TransactionTemplate**：该方法会被同类内部的定时任务调用，自调用不经过 Spring 代理，
`@Transactional` 不生效，用编程式事务才能保证「写归档 + 改状态」同时成立。

**取舍**：归档后查不到第 100 名以后的历史名次，需要时按流水重算；月末结束的赛季在次月 1 号凌晨归档，
若某天执行失败，次日仍会重新扫到，等价于自动重试。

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
| `yuedong.points.sport.points-per-10min` | 每满 10 分钟获得的运动积分，默认 1 |
| `yuedong.points.sport.daily-cap` | 单用户每日运动积分总上限，默认 100 |
| `yuedong.internal.token` | 调 user 内部接口 |

## 12. 一致性与限制

1. Redis 计数与 DB 流水不在同一事务：DB 失败会少发，不会多发。
2. 榜单以 Redis ZSet 为实时源，可能丢数据；每日 03:00 以流水重建，重建切换窗口仍有增量丢失风险（赛季最后一次重建丢的增量永久缺失），赛季结束时另有 `sport_board` 归档兜底。
3. 签到以 Redis 位图为事实源，DB 为审计：整月缺失由查询时按需回填，个别日期缺失由每日 03:20 对账补位；签到表只保留当月，更早月份无法回填。
4. `sport_board` 只归档每个赛季的前 100 名；第 100 名以后的历史名次需按流水重算。
5. **幂等键只保证「不重复」，不保证「第一次算对了」**：同一 `biz_key` 重投且分数不同时，
   代码只打 WARN（关键字「幂等命中但分数不一致」）留痕，不修正历史流水——流水不可改写，
   需要补偿时应另发一条 `adjust:` 前缀的调整流水。注意误报来源：当初若被日上限裁剪，入账分本就小于本次算出分。
6. **删记录后日计数不回退**：`handleInvalidated` 只写负数调整流水、不减少当日计数 key，
   同一天删除记录后再运动，额度仍按「已用」计算，可能少发。
6. **日上限只针对运动积分**：签到不计入 100 分上限，`totalPoints` 是运动 + 签到 + 调整的合计。
