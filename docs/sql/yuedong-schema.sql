# ============================================================
# 悦动 · 运动打卡与积分平台
# MySQL 8.x DDL
# 说明：
#   1. 按微服务拆库：yuedong_user、yuedong_sport、yuedong_points、yuedong_product
#   2. 不建跨库外键，服务间只保存逻辑 id
#   3. 金额统一用“分”存储
#   4. Redis 负责实时榜单/签到/运动日上限，MySQL 负责账本与归档
#   5. 导入时请使用 UTF-8 客户端：mysql --default-character-set=utf8mb4 ...
# ============================================================

SET NAMES utf8mb4;

-- ============================================================
-- 一、用户与认证服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_user`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_user`;

-- 用户表：登录凭证 + 角色，role 决定是否可访问 /api/admin/**；
-- uk_username 保证登录名唯一，idx_role_status 服务后台按角色筛选用户
CREATE TABLE IF NOT EXISTS `yd_user`
(
    `id`          bigint      NOT NULL COMMENT '用户id',
    `username`    varchar(50) NOT NULL COMMENT '登录名',
    `password`    varchar(100) NOT NULL COMMENT 'BCrypt密码',
    `nickname`    varchar(50) DEFAULT NULL COMMENT '昵称',
    `avatar`      varchar(255) DEFAULT NULL COMMENT '头像',
    `role`        varchar(20) NOT NULL DEFAULT 'USER' COMMENT '角色：USER/ADMIN',
    `status`      tinyint     NOT NULL DEFAULT 1 COMMENT '状态：0禁用 1启用',
    `create_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_username` (`username`),
    KEY `idx_role_status` (`role`, `status`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='平台用户';

-- 本地开发初始账号：admin/admin123、user/user123（生产环境请删除或改密）
INSERT IGNORE INTO `yd_user` (`id`, `username`, `password`, `nickname`, `role`, `status`)
VALUES (1, 'admin', '$2b$12$XkIdOS9OYOeBYeY/NUuO/eRbyh6R6Hkyw57xxWjbbrlwxyYi8jWPu', '管理员', 'ADMIN', 1),
       (2, 'user',  '$2b$12$IjVVxvuMIZa/SazGvDwGhuKU5nEB8X.Z4utsutF8t/slTuE22iOoa', '运动达人', 'USER', 1);


-- ============================================================
-- 二、运动服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_sport`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_sport`;

-- 用户自定义运动：名称只对本人可见，uk_user_name 保证同一用户不重名；
-- 有历史记录时只停用不物理删除，保证 sport_record 仍能回显名称
CREATE TABLE IF NOT EXISTS `user_sport`
(
    `id`          bigint       NOT NULL AUTO_INCREMENT COMMENT '用户运动id',
    `user_id`     bigint       NOT NULL COMMENT '所属用户id',
    `name`        varchar(20)  NOT NULL COMMENT '运动名称，用户自定义',
    `icon`        varchar(255) DEFAULT NULL COMMENT '图标',
    `status`      tinyint      NOT NULL DEFAULT 1 COMMENT '状态：0停用 1启用',
    `create_time` datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_name` (`user_id`, `name`),
    KEY `idx_user_status` (`user_id`, `status`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='用户自定义运动';

-- 运动记录：只保留“谁、什么运动、多久、何时提交”，积分由积分服务消费 MQ 事件后计算
CREATE TABLE IF NOT EXISTS `sport_record`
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

-- 事务发件箱：与业务数据同事务写入，由投递任务扫描后发送到 RabbitMQ。
-- 目的：解决「数据库提交成功但消息没发出去」的静默丢分；
-- status：0 待发、3 发送中（已被某个实例认领）、1 已发（Broker 已确认落盘）、2 失败（重试超限，需人工）。
-- 删除运动记录后仍需识别以前的请求，防止网络重试复活记录。
CREATE TABLE IF NOT EXISTS sport_submission (
    user_id BIGINT NOT NULL,
    request_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
    record_id BIGINT NOT NULL,
    user_sport_id BIGINT NOT NULL,
    duration_sec INT NOT NULL,
    PRIMARY KEY (user_id, request_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS `mq_outbox`
(
    claim_token VARCHAR(36) NULL,
    `id`            bigint       NOT NULL AUTO_INCREMENT COMMENT '主键',
    `event_id`      varchar(64)  NOT NULL COMMENT '事件唯一id，用于去重与排查',
    `exchange`      varchar(100) NOT NULL COMMENT '目标交换机',
    `routing_key`   varchar(100) NOT NULL COMMENT '路由键',
    `payload`       text         NOT NULL COMMENT '消息体 JSON',
    `status`        tinyint      NOT NULL DEFAULT 0 COMMENT '0待发 3发送中 1已发 2失败',
    `retry_count`   int          NOT NULL DEFAULT 0 COMMENT '已重试次数',
    `next_retry_at` datetime     DEFAULT NULL COMMENT '下次可发送/超时回收时间',
    `sent_at`       datetime     DEFAULT NULL COMMENT 'Broker 确认落盘的时间',
    `last_error`    varchar(500) DEFAULT NULL COMMENT '最近一次失败原因',
    `create_time`   datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_event` (`event_id`),
    KEY `idx_pending` (`status`, `id`),
    KEY `idx_cleanup` (`status`, `create_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='事务发件箱';


-- ============================================================
-- 三、积分服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_points`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_points`;

-- 赛季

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

CREATE TABLE IF NOT EXISTS `sport_season`
(
    `id`          int      NOT NULL AUTO_INCREMENT COMMENT '赛季id',
    `name`        varchar(50) NOT NULL COMMENT '赛季名称',
    `begin_date`  date     NOT NULL COMMENT '开始日期',
    `end_date`    date     NOT NULL COMMENT '结束日期',
    `status`      tinyint  NOT NULL DEFAULT 0 COMMENT '状态：0未开始 1进行中 2已结束',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_name` (`name`),
    KEY `idx_date` (`begin_date`, `end_date`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动赛季';

-- 用户赛季积分汇总：记流水时同事务增量维护，供榜单重建、归档、降级分页与单用户查分使用（免扫描大流水表 GROUP BY）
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

-- 赛季榜单归档：实时榜在 Redis ZSet，落库用于归档与重建核对
CREATE TABLE IF NOT EXISTS `sport_board`
(
    `id`        bigint NOT NULL AUTO_INCREMENT COMMENT '榜单记录id',
    `season_id` int    NOT NULL COMMENT '赛季id',
    `user_id`   bigint NOT NULL COMMENT '用户id',
    `points`    int    NOT NULL DEFAULT 0 COMMENT '赛季总积分',
    `rank_no`   int    DEFAULT NULL COMMENT '归档时的名次',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_season_user` (`season_id`, `user_id`),
    KEY `idx_season_points` (`season_id`, `points`),
    KEY `idx_season_rank` (`season_id`, `rank_no`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='赛季总榜归档';

-- 签到记录：MySQL 写路径权威事实源（与签到积分同事务提交），Redis BitMap 仅加速读并每日凌晨单向对账
CREATE TABLE IF NOT EXISTS `sport_sign_record`
(
    `id`          bigint   NOT NULL AUTO_INCREMENT COMMENT '签到记录id',
    `user_id`     bigint   NOT NULL COMMENT '用户id',
    `sign_date`   date     NOT NULL COMMENT '签到日期',
    `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_date` (`user_id`, `sign_date`),
    KEY `idx_sign_date` (`sign_date`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='签到记录';

-- 积分流水/账本：所有积分变动的唯一真相，余额由流水汇总得出
-- uk_user_biz：业务幂等键唯一（运动一次/签到一天/调整一次只入账一次）；
-- idx_user_date_type_points：今日积分按类型聚合与每日上限校验（覆盖索引，免回表）；
-- idx_user_sport_date：按运动维度统计；
-- idx_season_type：赛季汇总；idx_sport_record：反查某次运动产生的积分
CREATE TABLE IF NOT EXISTS `sport_points_record`
(
    `id`              bigint   NOT NULL AUTO_INCREMENT COMMENT '积分流水id',
    `user_id`         bigint   NOT NULL COMMENT '用户id',
    `sport_record_id` bigint   DEFAULT NULL COMMENT '运动记录id，签到等可为空',
    `user_sport_id`   bigint   DEFAULT NULL COMMENT '用户运动id，签到等可为空',
    `biz_key`         varchar(80) NOT NULL COMMENT '业务幂等键：sport:{id}/sign:{date}/adjust:{id}',
    `points_type`     tinyint  NOT NULL COMMENT '类型：1运动 2签到 3连续签到奖励 4调整',
    `points`          int      NOT NULL COMMENT '积分，负数表示扣回',
    `season_id`       int      DEFAULT NULL COMMENT '赛季id',
    `biz_date`        date     NOT NULL COMMENT '业务日期',
    `create_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_biz` (`user_id`, `biz_key`),
    -- 覆盖索引：今日积分按类型聚合时，过滤列、分组列、聚合列都在索引内，无需回表
    KEY `idx_user_date_type_points` (`user_id`, `biz_date`, `points_type`, `points`),
    KEY `idx_user_sport_date` (`user_id`, `user_sport_id`, `biz_date`),
    KEY `idx_season_type` (`season_id`, `points_type`),
    KEY `idx_sport_record` (`sport_record_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动积分流水，积分账本';


-- ============================================================
-- 四、商品/订单服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_product`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_product`;

-- 商品分类
CREATE TABLE IF NOT EXISTS `product_category`
(
    `id`          bigint      NOT NULL COMMENT '分类id',
    `name`        varchar(50) NOT NULL COMMENT '分类名称',
    `sort`        int         NOT NULL DEFAULT 0 COMMENT '排序',
    `status`      tinyint     NOT NULL DEFAULT 1 COMMENT '状态：0停用 1启用',
    `create_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_status_sort` (`status`, `sort`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动产品分类';

-- 商品：金额单位为分
CREATE TABLE IF NOT EXISTS `product`
(
    `id`           bigint       NOT NULL COMMENT '商品id',
    `category_id`  bigint       NOT NULL COMMENT '分类id',
    `name`         varchar(100) NOT NULL COMMENT '商品名称',
    `price`        int          NOT NULL COMMENT '价格，分',
    `stock`        int          NOT NULL DEFAULT 0 COMMENT '库存',
    `sold`         int          NOT NULL DEFAULT 0 COMMENT '已售数量',
    `cover_url`    varchar(255) DEFAULT NULL COMMENT '封面',
    `detail`       text COMMENT '商品详情',
    `status`       tinyint      NOT NULL DEFAULT 1 COMMENT '状态：0下架 1上架',
    `create_time`  datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`  datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_category_status` (`category_id`, `status`),
    KEY `idx_status_create` (`status`, `create_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动产品';

-- 优惠券模板
CREATE TABLE IF NOT EXISTS `coupon`
(
    `id`               bigint      NOT NULL COMMENT '优惠券id',
    `name`             varchar(50) NOT NULL COMMENT '优惠券名称',
    `discount_type`    tinyint     NOT NULL COMMENT '折扣类型：1无门槛 2折扣',
    `discount_value`   int         NOT NULL COMMENT '折扣值：无门槛存减免金额（分），折扣存折扣率（如80表示8折）',
    `total_num`        int         NOT NULL DEFAULT 0 COMMENT '总数量',
    `issue_num`        int         NOT NULL DEFAULT 0 COMMENT '已发放数量',
    `used_num`         int         NOT NULL DEFAULT 0 COMMENT '已使用数量',
    `user_limit`       int         NOT NULL DEFAULT 1 COMMENT '每人限领数量',
    `issue_begin_time` datetime    DEFAULT NULL COMMENT '发放开始时间',
    `issue_end_time`   datetime    DEFAULT NULL COMMENT '发放结束时间',
    `term_days`        int         NOT NULL DEFAULT 30 COMMENT '领取后有效天数',
    `status`           tinyint     NOT NULL DEFAULT 1 COMMENT '状态：1待发放 2发放中 3暂停 4已结束',
    `create_time`      datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`      datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_status_issue` (`status`, `issue_begin_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='优惠券';

-- 用户优惠券：id 采用雪花主键；若未来切为 MQ 异步发券，在入队前预生成 id 即可直接以主键实现幂等
CREATE TABLE IF NOT EXISTS `user_coupon`
(
    `id`              bigint   NOT NULL COMMENT '用户券id',
    `user_id`         bigint   NOT NULL COMMENT '用户id',
    `coupon_id`       bigint   NOT NULL COMMENT '优惠券id',
    `term_begin_time` datetime DEFAULT NULL COMMENT '有效期开始时间',
    `term_end_time`   datetime DEFAULT NULL COMMENT '有效期结束时间',
    `used_time`       datetime DEFAULT NULL COMMENT '使用时间',
    `status`          tinyint  NOT NULL DEFAULT 1 COMMENT '状态：1未使用 2已使用 3已过期',
    `create_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_user_status` (`user_id`, `status`),
    KEY `idx_coupon_id` (`coupon_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='用户优惠券';

-- 订单：金额单位为分；uk_request_id 保证下单幂等
CREATE TABLE IF NOT EXISTS `sport_order`
(
    `id`              bigint      NOT NULL COMMENT '订单id',
    `order_no`        varchar(32) NOT NULL COMMENT '订单号',
    `request_id`      varchar(64) COLLATE utf8mb4_bin DEFAULT NULL COMMENT '下单请求id，用于幂等',
    `user_id`         bigint      NOT NULL COMMENT '用户id',
    `total_amount`    int         NOT NULL COMMENT '商品总额，分',
    `discount_amount` int         NOT NULL DEFAULT 0 COMMENT '优惠金额，分',
    `pay_amount`      int         NOT NULL COMMENT '实付金额，分',
    `coupon_ids`      varchar(255) DEFAULT NULL COMMENT '使用的用户券id，逗号分隔',
    `seckill_id`      bigint       DEFAULT NULL COMMENT '秒杀活动id，普通订单为空',
    `status`          tinyint     NOT NULL DEFAULT 0 COMMENT '状态：0待支付 1已支付 2已取消 3已完成 4已退款',
    expire_at DATETIME(3) NOT NULL,
    `pay_time`        datetime    DEFAULT NULL COMMENT '支付时间',
    `close_time`      datetime    DEFAULT NULL COMMENT '关闭时间',
    `create_time`     datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`     datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_order_no` (`order_no`),
    UNIQUE KEY `uk_request_id` (`user_id`, `request_id`),
    KEY idx_expiry (status,expire_at),
    KEY `idx_user_status` (`user_id`, `status`),
    KEY `idx_seckill_user` (`seckill_id`, `user_id`),
    KEY `idx_create_time` (`create_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动产品订单';

-- 秒杀活动商品：独立库存池，金额单位为分
CREATE TABLE IF NOT EXISTS `seckill_product`
(
    `id`              bigint       NOT NULL COMMENT '秒杀活动id',
    `product_id`      bigint       NOT NULL COMMENT '关联商品id',
    `seckill_price`   int          NOT NULL COMMENT '秒杀价，分',
    `total_stock`     int          NOT NULL DEFAULT 0 COMMENT '秒杀总库存',
    `available_stock` int          NOT NULL DEFAULT 0 COMMENT '秒杀剩余库存',
    `per_user_limit`  int          NOT NULL DEFAULT 1 COMMENT '每人限购数量',
    `start_time`      datetime     NOT NULL COMMENT '开始时间',
    `end_time`        datetime     NOT NULL COMMENT '结束时间',
    `status`          tinyint      NOT NULL DEFAULT 0 COMMENT '状态：0未上线 1进行中 2已结束',
    `create_time`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_product_id` (`product_id`),
    KEY `idx_status_time` (`status`, `start_time`, `end_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='秒杀活动商品';

-- 订单明细
CREATE TABLE IF NOT EXISTS `sport_order_item`
(
    `id`              bigint       NOT NULL COMMENT '订单明细id',
    `order_id`        bigint       NOT NULL COMMENT '订单id',
    `product_id`      bigint       NOT NULL COMMENT '商品id',
    `product_name`    varchar(100) NOT NULL COMMENT '商品名称快照',
    `product_cover`   varchar(255) DEFAULT NULL COMMENT '商品封面快照',
    `price`           int          NOT NULL COMMENT '商品单价，分',
    `quantity`        int          NOT NULL DEFAULT 1 COMMENT '数量',
    `discount_amount` int          NOT NULL DEFAULT 0 COMMENT '分摊优惠金额，分',
    `real_amount`     int          NOT NULL COMMENT '实付金额，分',
    `create_time`     datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `idx_order_id` (`order_id`),
    KEY `idx_product_id` (`product_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动产品订单明细';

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
