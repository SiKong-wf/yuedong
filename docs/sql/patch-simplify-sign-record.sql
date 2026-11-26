-- ============================================================
-- 签到表简化迁移（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 变更：
--   1. 删除 continuous_days / points 两列（连续天数可重算，积分以流水为准）
--   2. 删除与 uk_user_date 完全重复的普通索引 idx_user_date
--   3. 新增 idx_sign_date(sign_date)：按月清理任务按 sign_date 单列范围删除，
--      以 user_id 开头的组合索引无法服务该条件
-- 注意：MySQL 不支持 DROP COLUMN IF EXISTS，重复执行会报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_points`;

ALTER TABLE `sport_sign_record`
    DROP COLUMN `continuous_days`,
    DROP COLUMN `points`;

ALTER TABLE `sport_sign_record`
    DROP INDEX `idx_user_date`;

ALTER TABLE `sport_sign_record`
    ADD INDEX `idx_sign_date` (`sign_date`);
