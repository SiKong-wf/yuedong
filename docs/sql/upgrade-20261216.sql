USE yuedong_sport;

-- 删除运动记录后仍需识别以前的请求，防止网络重试复活记录。
CREATE TABLE IF NOT EXISTS sport_submission (
    user_id BIGINT NOT NULL,
    request_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    record_id BIGINT NOT NULL,
    user_sport_id BIGINT NOT NULL,
    duration_sec INT NOT NULL,
    PRIMARY KEY (user_id, request_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE mq_outbox ADD COLUMN claim_token VARCHAR(36) NULL;

USE yuedong_points;

CREATE TABLE IF NOT EXISTS season_calendar (
    id TINYINT PRIMARY KEY
) ENGINE=InnoDB;
INSERT IGNORE INTO season_calendar (id) VALUES (1);

CREATE TABLE IF NOT EXISTS board_refresh (
    season_id INT NOT NULL,
    user_id BIGINT NOT NULL,
    version VARCHAR(36) NOT NULL,
    updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (season_id, user_id),
    KEY idx_refresh (updated_at)
) ENGINE=InnoDB;

USE yuedong_product;

-- 升级前先停止旧写入实例并排空领券和秒杀队列。按原默认期限回填存量订单。
ALTER TABLE sport_order ADD COLUMN expire_at DATETIME(3) NULL;
UPDATE sport_order SET expire_at = DATE_ADD(create_time, INTERVAL IF(seckill_id IS NULL, 30, 15) MINUTE)
WHERE expire_at IS NULL;
ALTER TABLE sport_order MODIFY expire_at DATETIME(3) NOT NULL,
    MODIFY request_id VARCHAR(64) COLLATE utf8mb4_bin DEFAULT NULL,
    DROP INDEX uk_request_id, ADD UNIQUE KEY uk_request_id(user_id,request_id),
    ADD KEY idx_expiry(status,expire_at);

CREATE TABLE IF NOT EXISTS purchase_request (
    id BIGINT PRIMARY KEY,
    kind VARCHAR(12) NOT NULL,
    user_id BIGINT NOT NULL,
    request_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    target_id BIGINT NOT NULL,
    qty INT NOT NULL,
    state VARCHAR(16) NOT NULL,
    reason VARCHAR(160),
    dirty BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_purchase (kind,user_id,request_id),
    KEY idx_pending (kind,target_id,state,user_id),
    KEY idx_recover (state,created_at),
    KEY idx_dirty (dirty,created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 保留旧订单的请求号和终态，升级后重试时仍返回原订单。
INSERT INTO purchase_request (id,kind,user_id,request_id,target_id,qty,state)
SELECT o.id,'SALE',o.user_id,COALESCE(o.request_id, CONCAT('legacy-',o.id)),o.seckill_id,
       COALESCE(SUM(i.quantity),1), IF(o.status=2,'CANCELLED','READY')
FROM sport_order o LEFT JOIN sport_order_item i ON i.order_id=o.id
WHERE o.seckill_id IS NOT NULL
GROUP BY o.id;
