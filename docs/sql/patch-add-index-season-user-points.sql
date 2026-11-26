-- ============================================================
-- 榜单重建索引补充（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 背景：榜单重建改为数据库侧聚合
--       SELECT user_id, SUM(points) FROM sport_points_record
--       WHERE season_id = ? GROUP BY user_id
-- 索引选择（基于 90 万行实测）：
--   仅 idx_season_type(season_id, points_type)      -> 4293 ms（聚合需要临时表）
--   加 (season_id, user_id)                        -> 4556 ms（每条索引项回表取 points，更慢）
--   加 (season_id, user_id, points) 覆盖索引        ->  540 ms（覆盖扫描，无回表、无临时表）
-- 因此这里建的是三列覆盖索引，而不是两列。
-- 注意：若已存在同名索引，重复执行会报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_points`;

ALTER TABLE `sport_points_record`
    ADD INDEX `idx_season_user_points` (`season_id`, `user_id`, `points`);
