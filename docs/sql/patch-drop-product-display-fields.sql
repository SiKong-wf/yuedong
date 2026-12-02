-- ============================================================
-- 商品表精简迁移（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 变更：删除未采用的副标题与轮播图展示字段，仅保留封面和图文详情
-- 注意：MySQL 不支持 DROP COLUMN IF EXISTS，重复执行会报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_product`;

ALTER TABLE `product`
    DROP COLUMN `subtitle`,
    DROP COLUMN `images_json`;
