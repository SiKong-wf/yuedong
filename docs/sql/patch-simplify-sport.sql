-- ============================================================
-- 运动/积分模型简化迁移（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 注意：会清空 sport_record 与 user_sport，并删除积分流水中类型 1/4 的记录
-- ============================================================

SET NAMES utf8mb4;

-- ---------- 运动库 ----------
USE `yuedong_sport`;

DROP TABLE IF EXISTS `sport_record_audit`;
DROP TABLE IF EXISTS `sport_challenge_user`;
DROP TABLE IF EXISTS `sport_challenge`;
DROP TABLE IF EXISTS `sport_points_rule`;
DROP TABLE IF EXISTS `sport_type`;

DROP TABLE IF EXISTS `sport_record`;
CREATE TABLE `sport_record`
(
    `id`            bigint   NOT NULL COMMENT '运动记录id',
    `user_id`       bigint   NOT NULL COMMENT '用户id',
    `user_sport_id` bigint   NOT NULL COMMENT '用户运动id',
    `duration_sec`  int      NOT NULL COMMENT '运动时长，秒',
    `create_time`   datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '提交时间',
    PRIMARY KEY (`id`),
    KEY `idx_user_time` (`user_id`, `create_time`),
    KEY `idx_user_sport` (`user_id`, `user_sport_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动记录';

TRUNCATE TABLE `user_sport`;

-- 去掉未被业务使用的更新时间
ALTER TABLE `user_sport` DROP COLUMN `update_time`;

-- ---------- 积分库 ----------
USE `yuedong_points`;

DELETE FROM `sport_points_record` WHERE `points_type` IN (1, 4);

ALTER TABLE `sport_points_record`
    DROP INDEX `idx_user_type_date`,
    DROP COLUMN `sport_type`,
    ADD COLUMN `user_sport_id` bigint DEFAULT NULL COMMENT '用户运动id，签到等可为空' AFTER `sport_record_id`,
    ADD KEY `idx_user_sport_date` (`user_id`, `user_sport_id`, `biz_date`);

-- 去掉未展示的备注字段
ALTER TABLE `sport_points_record` DROP COLUMN `remark`;
