# 06 · 运动服务 sport

## 1. 模块定位

`yuedong-sport`（8082）负责运动域：

- 运动类型、积分规则的查询与后台维护；
- 运动记录提交（计算原始积分、落库、发 MQ）；
- 本人记录分页/详情/删除（转为审核中）；
- 管理端记录分页与审核（通过/驳回、审核流水、失效事件）。

数据库：`yuedong_sport`；同时作为 RabbitMQ 生产者。

## 2. 代码结构

```text
yuedong-sport/src/main/java/com/yuedong/sport/
├── SportApplication.java
├── config/{MybatisPlusConfig,RabbitConfig}.java
├── controller/{SportController,AdminSportController}.java
├── service/{SportService,PointsCalculator}.java
├── mq/SportEventPublisher.java
├── mapper/{SportTypeMapper,SportPointsRuleMapper,SportRecordMapper,SportRecordAuditMapper}.java
└── domain/{dto,entity,vo}/
```

## 3. 数据模型

| 表 | 说明 | 关键约束 |
|---|---|---|
| `sport_type` | 运动类型（id/code/name/sort/status） | `uk_code` |
| `sport_points_rule` | 积分规则（unit/unit_value/points_per_unit/single_cap/daily_cap/status） | `uk_sport_type`（一种运动一条规则） |
| `sport_record` | 运动记录 | `uk_user_client(user_id, client_record_no)` 幂等 |
| `sport_record_audit` | 审核流水（before/after/action/reason） | 只追加 |
| `sport_challenge` / `sport_challenge_user` | 挑战（当前未在主链路使用） | `uk_challenge_user` |

记录状态：0 待计算、1 已计分、2 审核中、3 已失效。

## 4. SportService 方法

### 4.1 `createRecord(SportRecordFormDTO)`

```text
requireUser()
validateTime（起止时间非空，end > start）
按 sportType + status=1 取规则（limit 1）
PointsCalculator.calculate(distance, duration, rule)
构造 SportRecord（距离/卡路里缺省 0，source 默认 1，status=1）
save(record)  // DuplicateKeyException -> 40001
afterCommit 发 SportRecordCreatedEvent
```

- **事务边界**：记录落库与事件注册在同一事务；事件在 `afterCommit` 才真正发送。
- **幂等**：`uk_user_client` 唯一索引。
- **事件快照**：携带 `rawPoints` 与 `dailyCap`，积分服务不再回查规则，避免规则变更影响历史。

### 4.2 `pageMyRecords(SportRecordPageQuery)`

按 `userId` 过滤，可选运动类型/时间范围，按 `start_time` 倒序；批量补类型名。

### 4.3 `detail(Long id)`

查询条件同时带 `id + userId`，非本人记录按「不存在」处理。

### 4.4 `deleteMyRecord(Long id)`

- 仅本人记录；
- 已失效（3）不允许再次提交；
- 只把状态置为 2（审核中），**不物理删除、不发积分事件**；
- 是否扣回积分由管理员审核判定无效时触发。

### 4.5 `pageAdminRecords(AdminRecordPageQuery)`

管理员可分页查全部用户记录（按 userId/status/sportType/时间过滤），按 `create_time` 倒序。

### 4.6 `audit(Long id, AuditFormDTO)`

```text
action=1 -> after=1（已计分）
action=2 -> after=3（已失效）
更新 status（可写 remark）
插入 sport_record_audit（before/after）
若 after==3 -> publishInvalidated（afterCommit）
```

- 只有置为失效才发事件；通过操作不补发积分事件。
- 审核流水保留完整状态变更轨迹。

### 4.7 规则维护

| 方法 | 说明 |
|---|---|
| `listRules()` | 全部规则（含停用），按 sportType 升序 |
| `saveRule(RuleFormDTO)` | 校验类型存在；唯一冲突 → 409 |
| `updateRule(id, RuleFormDTO)` | 覆盖可编辑字段；唯一冲突 → 409 |

## 5. PointsCalculator

```java
units = distanceM / 1000.0 / max(unitValue, 1)   // unit=KM
      = durationSec / 60.0 / max(unitValue, 1)  // unit=MIN
points = floor(units) * max(pointsPerUnit, 0)
if (singleCap > 0) points = min(points, singleCap)
return max(points, 0)
```

约束：

- `unit` 只支持 `KM` / `MIN`，否则 40002；
- 距离/时长必须 > 0；
- **日上限 `dailyCap` 不在此处处理**，由积分服务消费事件时执行。

## 6. 事件发布

`SportEventPublisher`：

| routingKey | 事件 | 消费方 |
|---|---|---|
| `sport.record.created` | 创建/计分 | 积分创建队列 |
| `sport.record.invalidated` | 失效/扣回 | 积分失效队列 |

- 交换机：`yuedong.sport.topic`（Topic，持久化，不自动删除）。
- 发送时机：存在事务 → 注册 `afterCommit`；否则立即发送。
- 发送异常只记录日志，不阻断主流程（极端情况下可能丢事件，无补偿重试）。

`RabbitConfig`（sport）声明交换机与 `Jackson2JsonMessageConverter`；队列/死信由积分服务声明。

## 7. 接口

### 7.1 用户端（经网关 `/api/sport/**`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/sport/types` | 启用类型（公开） |
| GET | `/api/sport/rules` | 积分规则（公开） |
| POST | `/api/sport/records` | 提交记录 |
| GET | `/api/sport/records/page` | 本人记录分页 |
| GET | `/api/sport/records/{id}` | 记录详情 |
| DELETE | `/api/sport/records/{id}` | 转为审核中 |

### 7.2 管理端（经网关 `/api/admin/**`，需 ADMIN）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/sport/rules` | 全部规则 |
| POST | `/api/admin/sport/rules` | 新增规则 |
| PUT | `/api/admin/sport/rules/{id}` | 修改规则 |
| GET | `/api/admin/records/page` | 全量记录分页 |
| PUT | `/api/admin/records/{id}/audit` | 审核（action=1/2） |

## 8. 配置

| 配置 | 说明 |
|---|---|
| `server.port` | 8082 |
| `spring.datasource.url` | `yuedong_sport` |
| `spring.rabbitmq.*` | 5672 / guest |
| `spring.cloud.nacos...` | 注册发现 |
| `mybatis-plus.global-config.db-config.id-type` | `assign_id` |

## 9. 注意事项与已知限制

1. 事件发送为「尽力而为」：发送失败只记日志，没有本地消息表补偿；关键业务改造时应考虑 outbox。
2. 审核通过不补发积分：如果记录创建时事件丢失，通过审核也不会补分。
3. `deleteMyRecord` 是申诉语义，不是删除；真正扣分发生在审核驳回。
4. 记录状态与积分账本通过事件最终一致，查询时不要假设两者强一致。
