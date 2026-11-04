-- 修复 GBK 客户端导入导致的种子数据乱码
SET NAMES utf8mb4;

USE yuedong_user;
UPDATE yd_user SET nickname = '管理员' WHERE id = 1;
UPDATE yd_user SET nickname = '运动达人' WHERE id = 2;

USE yuedong_sport;
UPDATE sport_type SET name = '跑步' WHERE id = 1;
UPDATE sport_type SET name = '骑行' WHERE id = 2;
UPDATE sport_type SET name = '健身' WHERE id = 3;
UPDATE sport_type SET name = '快走' WHERE id = 4;
UPDATE sport_points_rule SET remark = '每1km+2分' WHERE id = 1;
UPDATE sport_points_rule SET remark = '每3km+1分' WHERE id = 2;
UPDATE sport_points_rule SET remark = '每10分钟+1分' WHERE id = 3;
UPDATE sport_points_rule SET remark = '每1km+1分' WHERE id = 4;

USE yuedong_points;
UPDATE sport_season SET name = '2026年11月赛季' WHERE id = 1;
