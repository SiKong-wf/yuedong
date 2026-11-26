-- ============================================================
-- 去掉赛季/归档表的时间字段（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 理由：
--   sport_season：赛季周期由 begin_date / end_date 表达，创建时间不提供额外信息；
--                 状态变更（关闭赛季）也没有任何地方读取更新时间。
--   sport_board：归档语义是「写一次、永不修改」，update_time 永远等于 create_time；
--                该表当前零引用，两个时间字段都无用途。
-- 注意：MySQL 不支持 DROP COLUMN IF EXISTS，重复执行会报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_points`;

ALTER TABLE `sport_season`
    DROP COLUMN `create_time`,
    DROP COLUMN `update_time`;

ALTER TABLE `sport_board`
    DROP COLUMN `create_time`,
    DROP COLUMN `update_time`;
