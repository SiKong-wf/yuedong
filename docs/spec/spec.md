# 悦动 · 运动/积分模型简化重构（Spec）

## 1. 背景与目标

当前运动域模型过度设计：`sport_type`（系统运动字典）、`sport_points_rule`（按类型/距离的积分规则）、
`sport_record_audit`（审核流水）、`sport_challenge` / `sport_challenge_user`（挑战赛）均不再需要。

本次重构目标：

1. 运动只保留两张表：`user_sport`（用户自建运动）+ `sport_record`（谁、什么运动、时长、提交时间）。
2. 积分来源收敛为两部分：**签到**（已有）、**运动**（按时长、单日上限）；**购物不返积分**。
3. 删除审核链路，改为「用户删除记录 = 物理删除 + 积分扣回」。
4. 存量运动数据清空，不迁移。

## 2. 已确认决策

| 项 | 决策 |
|---|---|
| `sport_type` | 删除表、实体、Mapper、接口 |
| `sport_points_rule` | 删除表、实体、Mapper、`RuleFormDTO`、管理端规则页 |
| `sport_record_audit` | 删除表、实体、Mapper、审核接口 |
| `sport_challenge` / `sport_challenge_user` | 删除表 |
| 运动创建方式 | 完全由用户创建，无系统默认运动 |
| 运动计分 | `floor(durationSec / 600) × 1` 分（每满 10 分钟 1 分） |
| 运动习惯上限 | 单用户单日运动积分上限 100 分 |
| 单次时长 | 必须 > 0 且 ≤ 6 小时（21600 秒） |
| 购物计分 | 不返积分（不做支付事件、不改商品服务） |
| 删除运动记录 | 物理删除；提交后发失效事件，积分侧写一条负数调整流水（类型 4） |
| `client_record_no` 幂等号 | 删除 |
| 存量数据 | `sport_record`、`user_sport` 清空；积分流水中类型 1/4 删除 |

## 3. 数据模型

### 3.1 yuedong_sport

删除表：`sport_type`、`sport_points_rule`、`sport_record_audit`、`sport_challenge`、`sport_challenge_user`。

重建 `sport_record`：

```sql
CREATE TABLE `sport_record` (
  `id`            bigint   NOT NULL COMMENT '运动记录id',
  `user_id`       bigint   NOT NULL COMMENT '用户id',
  `user_sport_id` bigint   NOT NULL COMMENT '用户运动id',
  `duration_sec`  int      NOT NULL COMMENT '运动时长，秒',
  `create_time`   datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '提交时间',
  PRIMARY KEY (`id`),
  KEY `idx_user_time` (`user_id`, `create_time`),
  KEY `idx_user_sport` (`user_id`, `user_sport_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运动记录';
```

`user_sport` 结构不变（`id` 自增、`user_id`、`name`、`icon`、`status`、时间；`uk_user_name`、`idx_user_status`）。
约束：提交记录时 `user_sport_id` 必须属于当前用户且 `status = 1`；停用的运动不允许再提交。

### 3.2 yuedong_points.sport_points_record

- 删除列 `sport_type`。
- 新增列 `user_sport_id bigint NULL COMMENT '用户运动id，签到/购物为空'`（位于 `sport_record_id` 之后）。
- 删除索引 `idx_user_type_date`，新增 `idx_user_sport_date (user_id, user_sport_id, biz_date)`。
- 数据清理：删除 `points_type IN (1,4)` 的流水；清理 Redis `yuedong:points:daily:*` 与 `yuedong:board:total:*`（榜单由 `BoardService` 重建）。

积分类型最终口径：`1` 运动、`2` 签到、`3` 连续签到奖励（保留兼容）、`4` 调整/扣回。

## 4. 接口契约

### 4.1 运动服务（/api/sport，经网关）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/sport/records` | 提交记录，body：`{userSportId, duration}`（duration 单位秒） |
| GET | `/sport/records/page` | 本人记录分页，参数：`userSportId, beginTime, endTime, pageNo, pageSize` |
| GET | `/sport/records/{id}` | 本人记录详情 |
| DELETE | `/sport/records/{id}` | 物理删除并触发积分扣回 |
| GET | `/sport/my-types` | 我的运动列表（已有，不变） |
| POST/PUT/DELETE | `/sport/my-types/**` | 我的运动增改删（已有，不变） |

已删除接口：`GET /sport/types`、`GET /sport/rules`、`POST/PUT /admin/sport/rules/**`、`PUT /admin/records/{id}/audit`。

管理端仅保留：`GET /admin/records/page`，参数 `userId, userSportId, beginTime, endTime`。

记录返回字段（`SportRecordVO`）：

```json
{ "id": 1, "userId": 2, "userSportId": 10, "sportName": "跑步", "duration": 3000, "submitTime": "2026-11-24 10:00:00" }
```

积分侧新增按记录查分接口（表结构不变）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/points/records/sport-points?recordIds=1,2` | 返回 `[{recordId, points}]`，仅含 `points_type=1` 的实际入账值；查不到表示未入账或结算为 0 分 |

### 4.2 MQ 事件

`sport.record.created` → `SportRecordCreatedEvent`

```
eventId, recordId, userId, userSportId, durationSec, bizDate(=提交日), occurredAt
```

`sport.record.invalidated` → `SportRecordInvalidatedEvent`

```
eventId, recordId, userId, bizDate, reason, occurredAt
```

## 5. 后端改动清单

### 5.1 yuedong-api

- 改 `dto/SportRecordCreatedEvent.java`：删 `sportType / rawPoints / dailyCap`，增 `userSportId / durationSec`。
- `dto/SportRecordInvalidatedEvent.java`：保持现有字段（无 `sportType`）。

### 5.2 yuedong-sport

删除文件：

- `domain/entity/SportType.java`、`SportPointsRule.java`、`SportRecordAudit.java`
- `mapper/SportTypeMapper.java`、`SportPointsRuleMapper.java`、`SportRecordAuditMapper.java`
- `domain/dto/RuleFormDTO.java`、`AuditFormDTO.java`
- `service/PointsCalculator.java`

修改：

- `domain/entity/SportRecord.java`：字段仅 `id, userId, userSportId, durationSec, createTime`。
- `domain/dto/SportRecordFormDTO.java`：仅 `userSportId(@NotNull)`、`duration(@NotNull, @Min(1))`。
- `domain/dto/SportRecordPageQuery.java`：`userSportId, beginTime, endTime`。
- `domain/dto/AdminRecordPageQuery.java`：`userId, userSportId, beginTime, endTime`（去 `status/sportType`）。
- `domain/vo/SportRecordVO.java`：`id, userId, userSportId, sportName, duration, submitTime`。
- `service/SportService.java` 重写：
  - `createRecord`：校验时长 1..21600；校验 `user_sport` 归属与启用；落库；发 `SportRecordCreatedEvent`（`bizDate = LocalDate.now()`）。
  - `pageMyRecords`：按 `userSportId`、`createTime` 范围过滤，`create_time desc`。
  - `detail`：带 `userId` 隔离。
  - `deleteMyRecord`：物理删除后发 `SportRecordInvalidatedEvent`（事务 afterCommit）。
  - `pageAdminRecords`：按 `userId`、`userSportId`、`createTime` 范围过滤。
  - `toVO`：批量补 `user_sport.name`（含停用项），`submitTime = createTime`。
- `controller/SportController.java`：删 `/types`、`/rules`。
- `controller/AdminSportController.java`：仅保留 `GET /admin/records/page`。
- `mq/SportEventPublisher.java`：逻辑不变（routing key 不变）。
- `config/RabbitConfig.java`：不变。
- `application.yml`：文件头注释去掉“审核/规则”。

### 5.3 yuedong-points

修改：

- `domain/entity/PointsRecord.java`：删 `sportType`，增 `userSportId`。
- `service/PointsService.java`：
  - 新增配置读取：`yuedong.points.sport.points-per-10min`（默认 1）、`yuedong.points.sport.daily-cap`（默认 100）。
  - `handleCreated`：`points = floor(durationSec/600) * pointsPer10Min`，≤0 直接返回；单 key Lua 原子扣日上限；写流水 `pointsType=1`、`userSportId`、`bizKey=sport:{recordId}`。
  - `ensureDailyCounter`：只按 `points_type=1` 汇总，去掉 `sportType` 维度。
  - `handleInvalidated`：调整流水复制 `userSportId`，`pointsType=4`，`bizKey=adjust:{recordId}`。
  - `addSignPoints`：不再设置 `sportType`。
  - `queryToday`：统计类型 1/2/4，运动项 `cap = sportDailyCap`。
  - `typeName`：1 运动积分、2 签到、3 连续签到奖励、4 调整。
- `mq/PointsMqListener.java`：不新增监听。
- `config/RabbitConfig.java`：拓扑不变（仅运动事件）。
- `resources/lua/add_points.lua`：改为单 key 单上限（KEYS[1] 当日运动积分、ARGV[1] 原始分、ARGV[2] 日上限）。
- `resources/application.yml`：替换 `daily-total-cap` 为上述两项配置。

### 5.4 前端 yuedong-web

- `src/api.js`：删除 types/rules 相关方法；保留并复用记录、我的运动接口。
- `src/views/SportRecords.vue`：
  - 表单仅“选择我的运动 + 时长（分钟/秒）”，提交 `{userSportId, duration}`。
  - 无“我的运动”时显示空状态并引导新增。
  - 列表列：运动名称、时长、提交时间、操作（删除）。
  - 删除“状态/距离/卡路里/起止时间/审核中”相关展示。
- `src/views/AdminRecords.vue`：筛选改为用户 ID、运动名称、时间范围；去掉状态筛选、审核按钮，只读。
- 删除 `src/views/AdminRules.vue`；同步删除 `src/router.js` 路由、`src/layouts/MainLayout.vue` 菜单项。
- `src/views/Dashboard.vue`、`src/views/Points.vue`：适配新字段；今日汇总展示运动（含上限）/签到，不出现购物积分。

### 5.5 SQL 与脚本

- 重写 `docs/sql/yuedong-schema.sql` 中运动库与积分库相关段落（与最终模型一致，可全新建库）。
- 新增 `docs/sql/patch-simplify-sport.sql`：一次性迁移（DROP 5 表、重建 `sport_record`、清空 `user_sport`、积分表改列改索引、删除类型 1/4 流水）。
- 更新 `scripts/smoke-test.sh`：先创建“我的运动”，再提交记录（仅 `userSportId + duration`）。

## 6. 迁移与验证

1. 停止 sport / points / product 进程（jar 被占用）。
2. 执行 `mvn -q -DskipTests package`，前端 `npm run build`。
3. 执行 `docs/sql/patch-simplify-sport.sql`；清理 Redis 日计数与赛季榜 key。
4. 以 `javaw -jar` 方式重启 sport / points / product，确认 Nacos 注册与健康检查。
5. 端到端验证：
   - 登录用户 → 新建“我的运动：跑步”。
   - 提交 `duration=3000`（50 分钟）→ 10 秒内积分流水出现 5 分（类型 1），今日运动积分 = 5/100。
   - 提交 `duration=600` → 1 分；提交 `duration=599` → 0 分且无流水。
   - 同一用户当日累计运动积分不超过 100。
   - 下单并支付 → 不产生任何积分流水。
   - 删除刚创建的运动记录 → 记录消失，出现 -5 分调整流水（类型 4）。
6. 回归：登录、签到、商城、订单、优惠券、排行榜、个人中心均正常；管理端记录页可查询。

## 7. 非目标

- 不保留运动历史数据，不做数据迁移。
- 不实现真实支付渠道；购物不设置积分返还。
- 不改动签到、赛季、榜单的核心算法。
