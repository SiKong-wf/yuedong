# 06 · 运动服务 sport

## 1. 模块定位

`yuedong-sport`（8082）负责运动域：

- 「我的运动」自定义运动的查询、新增、改名、停用/启用、删除；
- 运动记录提交（只落库 + 发 MQ 事件，**不计算积分**）；
- 本人记录分页/详情/删除（物理删除并异步扣分）；
- 管理端全量记录分页（只读）。

**计分不在本模块**：积分服务消费 `sport.record.created` 后按「每满 10 分钟 1 分」计算，并执行每日总上限。

数据库：`yuedong_sport`；同时作为 RabbitMQ 生产者。

## 2. 代码结构

```text
yuedong-sport/src/main/java/com/yuedong/sport/
├── SportApplication.java
├── config/{MybatisPlusConfig,RabbitConfig}.java
├── controller/{SportController,UserSportController,AdminSportController}.java
├── service/{SportService,UserSportService}.java
├── mq/SportEventOutbox.java                       # 事件写入发件箱
├── task/{OutboxTask,OutboxHealthCheck}.java        # 投递/清理 + 健康巡检
├── service/OutboxService.java                     # outbox 落库
├── mapper/{SportRecordMapper,UserSportMapper,MqOutboxMapper}.java
└── domain/{dto,entity,vo}/
```

## 3. 数据模型

| 表 | 说明 | 关键约束 |
|---|---|---|
| `user_sport` | 用户自定义运动（user_id/name/icon/status/create_time） | `uk_user_name(user_id, name)` |
| `sport_record` | 运动记录（user_id/user_sport_id/duration_sec/create_time） | 无唯一键 |

字段要点：

- `sport_record` 只有 5 个字段：`id`（雪花）、`user_id`、`user_sport_id`、`duration_sec`、`create_time`（DB 默认值）。
  **没有**距离、卡路里、开始/结束时间、状态、备注字段。
- `user_sport.status`：1 启用、0 停用；停用项保留是为了让历史记录仍能回显名称。

> 简化前存在 `sport_type`、`sport_points_rule`、`sport_record_audit`、`sport_challenge`、`sport_challenge_user`，
> 已由 `docs/sql/patch-simplify-sport.sql` 删除，当前库中不存在，也没有对应的 Mapper/Entity。

## 4. SportService

### 4.1 `createRecord(SportRecordFormDTO)`

```text
requireUser()
duration <= 0                     -> 40002 时长必须大于0
duration > 6*3600                 -> 40002 单次运动时长不能超过6小时
user_sport 不存在/非本人/非启用   -> 400 运动类型不存在或已停用
save(sport_record)                // id 雪花，create_time 由 DB 默认值生成
同事务写入 mq_outbox（sport.record.created，只带 durationSec + bizDate=今天）
投递任务异步发出 -> Broker 确认落盘后才标记已发
```

- **不算分**：本模块不读规则、不计算积分，事件里也没有积分字段。
- **无幂等键**：表上没有 `uk_user_client`，同一时长重复提交会产生多条记录并多次计分。
- **bizDate 取提交日**（`LocalDate.now()`），不是运动开始时间——记录本身没有开始时间字段。
- **时长上限 6 小时**是唯一的单次限制。

### 4.2 `pageMyRecords(SportRecordPageQuery)`

按 `userId` 过滤，可选 `userSportId`、`createTime` 区间；`create_time desc, id desc`；
批量取 `user_sport` 名称回填 `sportName`（已停用的也查出来，历史记录显示原名）。

### 4.3 `detail(Long id)`

查询条件同时带 `id + userId`，非本人记录按「不存在」处理（404）。

### 4.4 `deleteMyRecord(Long id)`

- 仅本人记录，不存在 → 404；
- **物理删除**（`removeById`），不做逻辑删除；
- 事务提交后发 `sport.record.invalidated`，`bizDate` 取原记录 `createTime` 的日期；
- 积分服务按原流水实际入账值扣回。

### 4.5 `pageAdminRecords(AdminRecordPageQuery)`

按 `userId`、`userSportId`、`createTime` 区间过滤，`create_time desc, id desc`；
不做用户隔离，管理员身份由网关 `/api/admin/**` 的角色校验保证。

### 4.6 计分归属（跨模块）

| 项目 | 现状 |
|---|---|
| 计分位置 | `PointsService#handleCreated`（积分服务） |
| 计分公式 | `floor(durationSec / 600) * points-per-10min`，不足 10 分钟的零头舍去 |
| 每日上限 | 全类型合计 `daily-cap`（默认 100），Lua 原子裁剪 |
| 分运动类型上限 | **无** |
| 单次积分上限 | **无**（只有 6 小时时长限制） |

## 5. UserSportService

| 方法 | 说明 |
|---|---|
| `listMy(includeDisabled)` | 默认只返回启用项；`includeDisabled=true` 供管理弹窗用；按 `create_time` 倒序 |
| `create(dto)` | 名称 trim 后 2~20 字；同一用户最多 50 个；`uk_user_name` 冲突 → 409（同名且已停用时给「可在管理中启用」提示） |
| `update(id, dto)` | **已有运动记录时禁止改名**（只能改图标），避免历史记录名称漂移；重名 → 409 |
| `delete(id)` | 无记录 → 物理删除；有记录 → 置 `status=0` 停用，保留历史回显 |
| `enable(id)` | 重新启用已停用的自定义运动 |

## 6. 事件发布

`SportEventOutbox`（旧 `SportEventPublisher` 已删除）：

| routingKey | 事件 | 消费方 |
|---|---|---|
| `sport.record.created` | 创建/计分 | 积分创建队列 |
| `sport.record.invalidated` | 删除/扣回 | 积分失效队列 |

- 交换机：`yuedong.sport.topic`（Topic，持久化，不自动删除）。
- **不再直接发送**：事件写入 `mq_outbox` 表，与业务数据共用调用方事务（`createRecord` / `deleteMyRecord` 均为 `@Transactional`），
  保证「记录在则消息在，记录回滚则消息不在」。
- **异步投递**：`OutboxTask#relay` 每 2 秒扫一次待发消息（`status=0 AND next_retry_at<=NOW()`，按 id 升序保证顺序），
  用条件更新 `UPDATE ... WHERE id=? AND status=0` 认领（影响行数 1 才算抢到），多副本无需分布式锁。
- **成功判定**：以 publisher confirm 的 `ack` 为准（`publisher-confirm-type: correlated` + `publisher-returns: true` +
  `template.mandatory: true`）。队列与消息均持久化，因此 ack 在落盘之后返回；同时检查 `CorrelationData#getReturned()`，
  因为「到了交换机但没有队列匹配」时 Broker 会先退回、再回 ack=true。
- **失败处理**：指数退避（2s→4s→…→300s）重试，上限 10 次转 `status=2` 并告警；不可路由的立即转失败。
- **清理**：每天 05:00 删除 7 天前的 `status=1`，分批 1000 行；`status=2` 永不自动删。
- **巡检**（`OutboxHealthCheck`，每 10 分钟，只读不加锁）：
  最老待发等待 > 120 秒（投递卡住）或 今日新增 `status=2` > 0（彻底失败）时打 error 日志，
  附带待发数、最老年龄、失败原因 Top 3；正常时每小时整点打一条 info 作为「任务存活」心跳。
  只告警不自动修复——失败消息的问题在于内容或配置本身，自动重发只会再失败一次。
- **日志落盘**：`logging.file.name=logs/yuedong-sport-${server.port}.log`，50MB 滚动、保留 7 天；
  告警只在控制台等于没有监控，重启即丢。
- `RabbitConfig`（sport）只声明交换机与 `Jackson2JsonMessageConverter`；队列/死信由积分服务声明。

## 7. 接口

### 7.1 用户端（网关 `/api/sport/**`，`StripPrefix=1`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/sport/records` | 提交记录，body `{userSportId, duration}` |
| GET | `/api/sport/records/page` | 本人记录分页 |
| GET | `/api/sport/records/{id}` | 记录详情 |
| DELETE | `/api/sport/records/{id}` | 物理删除并异步扣分 |
| GET | `/api/sport/my-types?all=false` | 我的运动列表 |
| POST | `/api/sport/my-types` | 新增自定义运动 |
| PUT | `/api/sport/my-types/{id}` | 改名/改图标 |
| DELETE | `/api/sport/my-types/{id}` | 删除或停用 |
| PUT | `/api/sport/my-types/{id}/enable` | 启用 |

### 7.2 管理端（网关 `/api/admin/**`，需 ADMIN）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/records/page` | 全量记录分页（只读） |

已移除的接口：`/api/sport/types`、`/api/sport/rules`、`/api/admin/sport/rules`、`/api/admin/records/{id}/audit`。

## 8. 配置

| 配置 | 说明 |
|---|---|
| `server.port` | 8082 |
| `spring.datasource.url` | `yuedong_sport` |
| `spring.rabbitmq.*` | 5672 / guest |
| `spring.cloud.nacos...` | 注册发现 |
| `mybatis-plus.global-config.db-config.id-type` | `assign_id` |

## 9. 注意事项与已知限制

1. 事件发送为「尽力而为」：失败只记日志，没有本地消息表补偿；关键业务改造时应考虑 outbox。
2. **无记录幂等键**：表上没有客户端幂等号，重复提交会重复计分。
3. 记录无状态字段，不存在「待审核 / 已失效」，也没有管理端审核动作。
4. 扣回金额取原流水实际入账值：若当天已触达日上限只入账了部分分，删除记录也只扣回那部分。
5. 删除后 Redis 日计数不回退：`handleInvalidated` 只写负数流水、不减少当日计数 key，
   因此当天删除记录后再次运动，额度仍按「已用」计算，可能少发（属刻意取舍，宁可少发不可多发）。
6. 记录状态与积分账本通过事件最终一致，查询时不要假设两者强一致。
