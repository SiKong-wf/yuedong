-- 增量升级脚本：新增用户赛季积分汇总表 user_season_points 并从历史流水回填。
USE yuedong_points;

CREATE TABLE IF NOT EXISTS `user_season_points`
(
    `season_id`   int      NOT NULL COMMENT '赛季id',
    `user_id`     bigint   NOT NULL COMMENT '用户id',
    `points`      int      NOT NULL DEFAULT 0 COMMENT '赛季净积分',
    `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`season_id`, `user_id`),
    KEY `idx_season_rank` (`season_id`, `points` DESC, `user_id` ASC)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='用户赛季积分汇总';

-- 按现有流水表回填各赛季用户净积分（可重复执行，幂等覆盖）
INSERT INTO user_season_points (season_id, user_id, points)
SELECT season_id, user_id, SUM(points)
FROM sport_points_record
WHERE season_id IS NOT NULL
GROUP BY season_id, user_id
HAVING SUM(points) <> 0
ON DUPLICATE KEY UPDATE points = VALUES(points);

-- 回填完成后删除原榜单聚合覆盖索引（后续重建/降级/归档已改读 user_season_points），减少流水表写入开销
ALTER TABLE `sport_points_record` DROP INDEX `idx_season_user_points`;
