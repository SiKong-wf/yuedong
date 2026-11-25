# 任务清单（按依赖顺序）

## T1. 数据契约（yuedong-api）
- [ ] 改 `SportRecordCreatedEvent`：`eventId, recordId, userId, userSportId, durationSec, bizDate, occurredAt`
- 验收：`mvn -q -pl yuedong-api -am -DskipTests install` 通过

## T2. 数据库脚本
- [ ] 重写 `docs/sql/yuedong-schema.sql` 运动库/积分库段落
- [ ] 新增 `docs/sql/patch-simplify-sport.sql`（DROP 5 表、重建 sport_record、TRUNCATE user_sport、points 改列改索引、删类型 1/4 流水）
- 验收：脚本可在本地 MySQL 8 一次性执行成功

## T3. 运动服务（yuedong-sport）
- [ ] 删除 7 个类：SportType/SportPointsRule/SportRecordAudit + 3 Mapper + PointsCalculator
- [ ] 删除 RuleFormDTO、AuditFormDTO
- [ ] 精简 SportRecord / SportRecordFormDTO / SportRecordPageQuery / AdminRecordPageQuery / SportRecordVO
- [ ] 重写 SportService（create/pageMy/detail/delete/pageAdmin）
- [ ] 精简 SportController、AdminSportController
- [ ] 清理 application.yml 注释
- 验收：`mvn -q -pl yuedong-sport -am -DskipTests package` 通过，无残留引用

## T4. 积分服务（yuedong-points）
- [ ] PointsRecord 删 sportType、加 userSportId
- [ ] 改 add_points.lua 为单 key 单上限
- [ ] 重写 PointsService 计分入口（运动按时长、签到兼容，购物不返积分）
- [ ] application.yml 新配置项
- 验收：`mvn -q -pl yuedong-points -am -DskipTests package` 通过

## T5. 前端（yuedong-web）
- [ ] SportRecords.vue 改为「我的运动 + 时长」提交流程与空状态
- [ ] AdminRecords.vue 去审核/状态筛选，改只读筛选
- [ ] 删除 AdminRules.vue，清理 router.js / MainLayout.vue / api.js 引用
- [ ] Dashboard.vue、Points.vue 适配新字段，展示运动/签到
- 验收：`npm run build` 通过

## T6. 迁移与回归
- [ ] 停服、打包、执行 SQL、清理 Redis daily/board key、重启 sport/points/product
- [ ] smoke-test.sh 更新并跑通
- [ ] E2E：50 分钟得 5 分；600 秒得 1 分；599 秒 0 分；日上限 100；单次 ≤6 小时；支付不产积分；删除记录扣 5 分
- 验收：spec 第 6 节全部通过
