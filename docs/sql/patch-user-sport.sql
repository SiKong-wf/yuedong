-- 用户自定义运动功能补丁（可重复执行）
-- 适用：已按 yuedong-schema.sql 初始化过的本地库
-- 执行：mysql --default-character-set=utf8mb4 -uroot -p < docs/sql/patch-user-sport.sql
SET NAMES utf8mb4;
USE `yuedong_sport`;

-- 1. 用户自定义运动表
CREATE TABLE IF NOT EXISTS `user_sport`
(
    `id`          bigint       NOT NULL AUTO_INCREMENT COMMENT '用户运动id',
    `user_id`     bigint       NOT NULL COMMENT '所属用户id',
    `name`        varchar(20)  NOT NULL COMMENT '运动名称，用户自定义',
    `icon`        varchar(255) DEFAULT NULL COMMENT '图标',
    `status`      tinyint      NOT NULL DEFAULT 1 COMMENT '状态：0停用 1启用',
    `create_time` datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_name` (`user_id`, `name`),
    KEY `idx_user_status` (`user_id`, `status`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='用户自定义运动';

-- 2. sport_record 增加 user_sport_id（MySQL 不支持 ADD COLUMN IF NOT EXISTS，用元数据判断）
SET @col_exists = (SELECT COUNT(*)
                   FROM information_schema.COLUMNS
                   WHERE TABLE_SCHEMA = 'yuedong_sport'
                     AND TABLE_NAME = 'sport_record'
                     AND COLUMN_NAME = 'user_sport_id');
SET @ddl = IF(@col_exists = 0,
              'ALTER TABLE `sport_record` ADD COLUMN `user_sport_id` bigint DEFAULT NULL COMMENT ''用户自定义运动id，系统预设为空'' AFTER `sport_type`',
              'SELECT 1');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @idx_exists = (SELECT COUNT(*)
                   FROM information_schema.STATISTICS
                   WHERE TABLE_SCHEMA = 'yuedong_sport'
                     AND TABLE_NAME = 'sport_record'
                     AND INDEX_NAME = 'idx_user_sport');
SET @ddl = IF(@idx_exists = 0,
              'ALTER TABLE `sport_record` ADD KEY `idx_user_sport` (`user_id`, `user_sport_id`)',
              'SELECT 1');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- 3. 系统类型与规则：新增 CUSTOM，并把现有规则统一改为按分钟计分
INSERT IGNORE INTO `sport_type` (`id`, `code`, `name`, `unit`, `sort`, `status`)
VALUES (9, 'CUSTOM', '自定义运动', 'MIN', 99, 1);

INSERT IGNORE INTO `sport_points_rule`
(`id`, `sport_type`, `unit_value`, `unit`, `points_per_unit`, `single_cap`, `daily_cap`, `status`, `remark`)
VALUES (5, 9, 10, 'MIN', 1, 20, 0, 1, '自定义运动：每10分钟1分');

UPDATE `sport_type` SET `unit` = 'MIN';
UPDATE `sport_points_rule`
SET `unit`            = 'MIN',
    `unit_value`      = 10,
    `points_per_unit` = 1,
    `single_cap`      = 20
WHERE `sport_type` IN (1, 2, 3, 4);
UPDATE `sport_points_rule` SET `daily_cap` = 0 WHERE `sport_type` = 9;
