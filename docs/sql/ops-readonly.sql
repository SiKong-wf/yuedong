-- ============================================================
-- 悦动 Copilot · 只读运维账号授权脚本（最小权限，仅 127.0.0.1）
-- 权威 DDL：docs/sql/yuedong-schema.sql
--
-- 说明：
--   1. 四库逐库授权 SELECT，不使用通配主机 `%`；
--   2. 应用层（ops_mcp/metrics.py）固定启用 SET SESSION TRANSACTION READ ONLY，
--      仅运行命名参数化聚合模板，严禁任意 SQL 与 SELECT yd_user.password；
--   3. 使用前请将下面的占位密码替换为本地强口令，并通过环境变量传入：
--      YUEDONG_RO_HOST=127.0.0.1 YUEDONG_RO_PORT=3306
--      YUEDONG_RO_USER=yuedong_ro YUEDONG_RO_PASSWORD=...
-- ============================================================

CREATE USER IF NOT EXISTS 'yuedong_ro'@'127.0.0.1'
    IDENTIFIED BY 'CHANGE_ME_LOCAL_RO_PASSWORD';

GRANT SELECT ON `yuedong_user`.*    TO 'yuedong_ro'@'127.0.0.1';
GRANT SELECT ON `yuedong_sport`.*   TO 'yuedong_ro'@'127.0.0.1';
GRANT SELECT ON `yuedong_points`.*  TO 'yuedong_ro'@'127.0.0.1';
GRANT SELECT ON `yuedong_product`.* TO 'yuedong_ro'@'127.0.0.1';

FLUSH PRIVILEGES;

-- 复核授权边界（确认只有四库 SELECT，无写权限）
SHOW GRANTS FOR 'yuedong_ro'@'127.0.0.1';
