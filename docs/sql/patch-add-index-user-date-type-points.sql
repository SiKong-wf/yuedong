-- ============================================================
-- 今日积分聚合的覆盖索引（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 背景：今日积分查询改为数据库侧聚合
--       SELECT points_type, SUM(points) FROM sport_points_record
--       WHERE user_id = ? AND biz_date = ? GROUP BY points_type
-- 索引选择：
--   原 idx_user_date(user_id, biz_date) 只能过滤，分组列 points_type 与聚合列 points 需回表；
--   改为 (user_id, biz_date, points_type, points) 后，过滤/分组/求和全部在索引内完成。
-- 说明：新索引的前两列与原索引相同，原索引成为冗余前缀，故一并删除；
--       仅按 user_id 过滤的查询仍可走 uk_user_biz(user_id, biz_key) 的最左前缀。
-- 注意：若已存在同名索引，重复执行会报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_points`;

ALTER TABLE `sport_points_record`
    DROP INDEX `idx_user_date`,
    ADD INDEX `idx_user_date_type_points` (`user_id`, `biz_date`, `points_type`, `points`);
