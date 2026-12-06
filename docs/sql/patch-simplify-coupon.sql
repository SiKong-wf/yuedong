-- ============================================================
-- 优惠券表精简迁移（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 变更：
--   1. 删除已废弃的每满减(1)与满减(4)券模板及对应用户券记录
--   2. 将原无门槛(3)迁移为新枚举 1（2 折扣保持不变）
--   3. 删除 coupon 表的 threshold_amount 与 max_discount_amount 两列
--   4. 更新 discount_type / discount_value 列注释
--   5. 合并 coupon.status 为 1待发放 2发放中 3暂停 4已结束，并迁移存量状态值
--   6. 删除 user_coupon 表的 uk_request_id 索引与 request_id 列（改由雪花主键 id 承担幂等）
-- 注意：MySQL 不支持 DROP COLUMN IF EXISTS，重复执行会报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_product`;

-- 清理旧的每满减(1)与满减(4)及其用户券
DELETE FROM `user_coupon`
WHERE `coupon_id` IN (SELECT `id` FROM `coupon` WHERE `discount_type` IN (1, 4));

DELETE FROM `coupon`
WHERE `discount_type` IN (1, 4);

-- 旧无门槛(3)迁移为新枚举 1（无门槛）
UPDATE `coupon`
SET `discount_type` = 1
WHERE `discount_type` = 3;

-- 合并状态值（旧2未开始→1待发放、旧3发放中→2发放中、旧5暂停→3暂停、旧4已结束→4已结束）
UPDATE `coupon`
SET `status` = CASE `status`
                   WHEN 2 THEN 1
                   WHEN 3 THEN 2
                   WHEN 5 THEN 3
                   ELSE `status`
               END;

ALTER TABLE `coupon`
    DROP COLUMN `threshold_amount`,
    DROP COLUMN `max_discount_amount`,
    MODIFY COLUMN `discount_type` tinyint NOT NULL COMMENT '折扣类型：1无门槛 2折扣',
    MODIFY COLUMN `discount_value` int NOT NULL COMMENT '折扣值：无门槛存减免金额（分），折扣存折扣率（如80表示8折）',
    MODIFY COLUMN `status` tinyint NOT NULL DEFAULT 1 COMMENT '状态：1待发放 2发放中 3暂停 4已结束';

ALTER TABLE `user_coupon`
    DROP INDEX `uk_request_id`,
    DROP COLUMN `request_id`;
