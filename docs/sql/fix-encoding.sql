-- 修复 GBK 客户端导入导致的种子数据乱码
-- 适用场景：先以错误编码导入过种子数据，中文变成乱码；本脚本只改文本，不动主键与业务字段
-- 前提：库表已存在且种子 id 与 yuedong-schema.sql 一致
SET NAMES utf8mb4;

-- 用户库：修正两个初始账号昵称
USE yuedong_user;
UPDATE yd_user SET nickname = '管理员' WHERE id = 1;
UPDATE yd_user SET nickname = '运动达人' WHERE id = 2;

-- 运动库：修正运动类型名称
USE yuedong_sport;
UPDATE sport_type SET name = '跑步' WHERE id = 1;
UPDATE sport_type SET name = '骑行' WHERE id = 2;
UPDATE sport_type SET name = '健身' WHERE id = 3;
UPDATE sport_type SET name = '快走' WHERE id = 4;
UPDATE sport_points_rule SET remark = '每1km+2分' WHERE id = 1;
UPDATE sport_points_rule SET remark = '每3km+1分' WHERE id = 2;
UPDATE sport_points_rule SET remark = '每10分钟+1分' WHERE id = 3;
UPDATE sport_points_rule SET remark = '每1km+1分' WHERE id = 4;

-- 积分库：修正赛季名称
USE yuedong_points;
UPDATE sport_season SET name = '2026年11月赛季' WHERE id = 1;
