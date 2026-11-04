-- ============================================================
-- 悦动 · 运动打卡与积分平台
-- MySQL 8.x DDL
-- 说明：
--   1. 按微服务拆库：yuedong_sport、yuedong_points、yuedong_product
--   2. 不建跨库外键，服务间只保存逻辑 id
--   3. 金额统一用“分”存储
--   4. Redis 负责实时榜单/签到/积分上限，MySQL 负责账本与归档
--   5. 导入时请使用 UTF-8 客户端：mysql --default-character-set=utf8mb4 ...
-- ============================================================

SET NAMES utf8mb4;

-- ============================================================
-- 一、用户与认证服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_user`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_user`;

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

CREATE TABLE IF NOT EXISTS `sport_type`
(
    `id`          int         NOT NULL COMMENT '运动类型id',
    `code`        varchar(20) NOT NULL COMMENT '类型编码：RUN/RIDE/FITNESS/WALK',
    `name`        varchar(20) NOT NULL COMMENT '类型名称',
    `unit`        varchar(10) NOT NULL COMMENT '计量单位：KM/MIN',
    `icon`        varchar(255) DEFAULT NULL COMMENT '图标',
    `sort`        int         NOT NULL DEFAULT 0 COMMENT '排序',
    `status`      tinyint     NOT NULL DEFAULT 1 COMMENT '状态：0停用 1启用',
    `create_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_code` (`code`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动类型';

CREATE TABLE IF NOT EXISTS `sport_points_rule`
(
    `id`               bigint   NOT NULL AUTO_INCREMENT COMMENT '规则id',
    `sport_type`       int      NOT NULL COMMENT '运动类型id',
    `unit_value`       int      NOT NULL DEFAULT 1 COMMENT '每多少个单位计一次分，例如骑行每3km',
    `unit`             varchar(10) NOT NULL COMMENT '单位：KM/MIN',
    `points_per_unit`  int      NOT NULL COMMENT '每单位积分',
    `single_cap`       int      NOT NULL DEFAULT 0 COMMENT '单次积分上限，0表示不限制',
    `daily_cap`        int      NOT NULL DEFAULT 0 COMMENT '每日该类型积分上限，0表示不限制',
    `status`           tinyint  NOT NULL DEFAULT 1 COMMENT '状态：0停用 1启用',
    `remark`           varchar(255) DEFAULT NULL COMMENT '备注',
    `create_time`      datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`      datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_sport_type` (`sport_type`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动积分规则';

CREATE TABLE IF NOT EXISTS `sport_record`
(
    `id`                bigint   NOT NULL COMMENT '运动记录id',
    `user_id`           bigint   NOT NULL COMMENT '用户id',
    `sport_type`        int      NOT NULL COMMENT '运动类型id',
    `distance_m`        int      NOT NULL DEFAULT 0 COMMENT '距离，米',
    `duration_sec`      int      NOT NULL DEFAULT 0 COMMENT '时长，秒',
    `calories`          int      NOT NULL DEFAULT 0 COMMENT '卡路里',
    `raw_points`        int      NOT NULL DEFAULT 0 COMMENT '按规则计算出的原始积分',
    `start_time`        datetime NOT NULL COMMENT '运动开始时间',
    `end_time`          datetime NOT NULL COMMENT '运动结束时间',
    `source`            tinyint  NOT NULL DEFAULT 1 COMMENT '来源：1手动 2设备 3第三方',
    `client_record_no`  varchar(64) DEFAULT NULL COMMENT '客户端幂等号，同一用户下唯一',
    `status`            tinyint  NOT NULL DEFAULT 0 COMMENT '状态：0待计算 1已计分 2审核中 3已失效',
    `device_id`         varchar(64) DEFAULT NULL COMMENT '设备标识',
    `remark`            varchar(255) DEFAULT NULL COMMENT '备注/申诉原因',
    `create_time`       datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`       datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_client` (`user_id`, `client_record_no`),
    KEY `idx_user_start` (`user_id`, `start_time`),
    KEY `idx_status_time` (`status`, `create_time`),
    KEY `idx_type_start` (`sport_type`, `start_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动记录';

CREATE TABLE IF NOT EXISTS `sport_record_audit`
(
    `id`            bigint   NOT NULL AUTO_INCREMENT COMMENT '审核记录id',
    `record_id`     bigint   NOT NULL COMMENT '运动记录id',
    `admin_id`      bigint   NOT NULL COMMENT '管理员id',
    `action`        tinyint  NOT NULL COMMENT '动作：1通过 2判定无效 3调整积分',
    `before_status` tinyint  DEFAULT NULL COMMENT '变更前状态',
    `after_status`  tinyint  DEFAULT NULL COMMENT '变更后状态',
    `reason`        varchar(255) DEFAULT NULL COMMENT '原因',
    `create_time`   datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `idx_record_id` (`record_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动记录审核日志';

-- 可选：挑战赛（品牌/主题活动由管理员创建）
CREATE TABLE IF NOT EXISTS `sport_challenge`
(
    `id`           bigint       NOT NULL COMMENT '挑战赛id',
    `name`         varchar(100) NOT NULL COMMENT '挑战赛名称',
    `brand_name`   varchar(100) DEFAULT NULL COMMENT '品牌名称',
    `begin_time`   datetime     NOT NULL COMMENT '开始时间',
    `end_time`     datetime     NOT NULL COMMENT '结束时间',
    `target_type`  tinyint      NOT NULL DEFAULT 1 COMMENT '目标类型：1运动积分 2距离 3打卡天数',
    `target_value` int          NOT NULL DEFAULT 0 COMMENT '目标值',
    `coupon_id`    bigint       DEFAULT NULL COMMENT '奖励优惠券id',
    `status`       tinyint      NOT NULL DEFAULT 0 COMMENT '状态：0未开始 1进行中 2已结束 3暂停',
    `create_by`    bigint       DEFAULT NULL COMMENT '创建管理员id',
    `create_time`  datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`  datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_status_time` (`status`, `begin_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动挑战赛';

CREATE TABLE IF NOT EXISTS `sport_challenge_user`
(
    `id`           bigint   NOT NULL AUTO_INCREMENT COMMENT '主键',
    `challenge_id` bigint   NOT NULL COMMENT '挑战赛id',
    `user_id`      bigint   NOT NULL COMMENT '用户id',
    `join_time`    datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '参加时间',
    `points`       int      NOT NULL DEFAULT 0 COMMENT '挑战赛内积分',
    `status`       tinyint  NOT NULL DEFAULT 1 COMMENT '状态：1参加中 2已完成 3已放弃',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_challenge_user` (`challenge_id`, `user_id`),
    KEY `idx_user_id` (`user_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='用户挑战赛参与记录';

-- 示例基础数据
INSERT IGNORE INTO `sport_type` (`id`, `code`, `name`, `unit`, `sort`, `status`)
VALUES (1, 'RUN', '跑步', 'KM', 1, 1),
       (2, 'RIDE', '骑行', 'KM', 2, 1),
       (3, 'FITNESS', '健身', 'MIN', 3, 1),
       (4, 'WALK', '快走', 'KM', 4, 1);

INSERT IGNORE INTO `sport_points_rule`
(`id`, `sport_type`, `unit_value`, `unit`, `points_per_unit`, `single_cap`, `daily_cap`, `status`, `remark`)
VALUES (1, 1, 1, 'KM', 2, 20, 50, 1, '每1km+2分'),
       (2, 2, 3, 'KM', 1, 20, 30, 1, '每3km+1分'),
       (3, 3, 10, 'MIN', 1, 20, 30, 1, '每10分钟+1分'),
       (4, 4, 1, 'KM', 1, 10, 30, 1, '每1km+1分');


-- ============================================================
-- 三、积分与榜单服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_points`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_points`;

CREATE TABLE IF NOT EXISTS `sport_points_record`
(
    `id`              bigint   NOT NULL AUTO_INCREMENT COMMENT '积分流水id',
    `user_id`         bigint   NOT NULL COMMENT '用户id',
    `sport_record_id` bigint   DEFAULT NULL COMMENT '运动记录id，签到等可为空',
    `sport_type`      int      NOT NULL DEFAULT 0 COMMENT '运动类型id，签到为0',
    `biz_key`         varchar(80) NOT NULL COMMENT '业务幂等键：sport:{id}/sign:{date}/streak:{date}/adjust:{uuid}',
    `points_type`     tinyint  NOT NULL COMMENT '类型：1运动 2签到 3连续签到奖励 4调整',
    `points`          int      NOT NULL COMMENT '积分，负数表示扣回',
    `season_id`       int      DEFAULT NULL COMMENT '赛季id',
    `biz_date`        date     NOT NULL COMMENT '业务日期，用于按日统计',
    `remark`          varchar(255) DEFAULT NULL COMMENT '备注',
    `create_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_biz` (`user_id`, `biz_key`),
    KEY `idx_user_date` (`user_id`, `biz_date`),
    KEY `idx_user_type_date` (`user_id`, `sport_type`, `biz_date`),
    KEY `idx_season_type` (`season_id`, `points_type`),
    KEY `idx_sport_record` (`sport_record_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动积分流水，积分账本';

CREATE TABLE IF NOT EXISTS `sport_sign_record`
(
    `id`              bigint   NOT NULL AUTO_INCREMENT COMMENT '签到记录id',
    `user_id`         bigint   NOT NULL COMMENT '用户id',
    `sign_date`       date     NOT NULL COMMENT '签到日期',
    `continuous_days` int      NOT NULL DEFAULT 1 COMMENT '连续签到天数',
    `points`          int      NOT NULL DEFAULT 0 COMMENT '本次签到总积分',
    `create_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_date` (`user_id`, `sign_date`),
    KEY `idx_user_date` (`user_id`, `sign_date`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='签到记录（Redis BitMap 的落库审计）';

CREATE TABLE IF NOT EXISTS `sport_season`
(
    `id`          int         NOT NULL AUTO_INCREMENT COMMENT '赛季id',
    `name`        varchar(50) NOT NULL COMMENT '赛季名称',
    `begin_date`  date        NOT NULL COMMENT '开始日期',
    `end_date`    date        NOT NULL COMMENT '结束日期',
    `status`      tinyint     NOT NULL DEFAULT 0 COMMENT '状态：0未开始 1进行中 2已结束',
    `create_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_name` (`name`),
    KEY `idx_date` (`begin_date`, `end_date`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动赛季';

CREATE TABLE IF NOT EXISTS `sport_board`
(
    `id`          bigint   NOT NULL AUTO_INCREMENT COMMENT '榜单记录id',
    `season_id`   int      NOT NULL COMMENT '赛季id',
    `user_id`     bigint   NOT NULL COMMENT '用户id',
    `points`      int      NOT NULL DEFAULT 0 COMMENT '赛季总积分',
    `rank_no`     int      DEFAULT NULL COMMENT '归档时的名次',
    `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_season_user` (`season_id`, `user_id`),
    KEY `idx_season_points` (`season_id`, `points`),
    KEY `idx_season_rank` (`season_id`, `rank_no`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='赛季总榜归档（实时榜在 Redis ZSet）';

-- 示例赛季：按实际运行时间调整
INSERT IGNORE INTO `sport_season` (`id`, `name`, `begin_date`, `end_date`, `status`)
VALUES (1, '2026年11月赛季', '2026-11-01', '2026-11-30', 1);


-- ============================================================
-- 四、商品、优惠券与订单服务库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `yuedong_product`
    CHARACTER SET 'utf8mb4' COLLATE 'utf8mb4_general_ci';
USE `yuedong_product`;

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

CREATE TABLE IF NOT EXISTS `product`
(
    `id`          bigint       NOT NULL COMMENT '商品id',
    `category_id` bigint       NOT NULL COMMENT '分类id',
    `name`        varchar(100) NOT NULL COMMENT '商品名称',
    `subtitle`    varchar(255) DEFAULT NULL COMMENT '副标题',
    `price`       int          NOT NULL COMMENT '价格，分',
    `stock`       int          NOT NULL DEFAULT 0 COMMENT '库存',
    `sold`        int          NOT NULL DEFAULT 0 COMMENT '已售数量',
    `cover_url`   varchar(255) DEFAULT NULL COMMENT '封面',
    `images_json` text         DEFAULT NULL COMMENT '轮播图 JSON',
    `detail`      text         DEFAULT NULL COMMENT '商品详情',
    `status`      tinyint      NOT NULL DEFAULT 1 COMMENT '状态：0下架 1上架',
    `create_time` datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time` datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_category_status` (`category_id`, `status`),
    KEY `idx_status_create` (`status`, `create_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动产品';

CREATE TABLE IF NOT EXISTS `coupon`
(
    `id`                  bigint      NOT NULL COMMENT '优惠券id',
    `name`                varchar(50) NOT NULL COMMENT '优惠券名称',
    `discount_type`       tinyint     NOT NULL COMMENT '折扣类型：1每满减 2折扣 3无门槛 4满减',
    `discount_value`      int         NOT NULL COMMENT '折扣值，满减存金额（分），折扣存折扣率',
    `threshold_amount`    int         NOT NULL DEFAULT 0 COMMENT '使用门槛，分',
    `max_discount_amount` int         NOT NULL DEFAULT 0 COMMENT '最高优惠金额，分，0不限制',
    `total_num`           int         NOT NULL DEFAULT 0 COMMENT '总数量',
    `issue_num`           int         NOT NULL DEFAULT 0 COMMENT '已发放数量',
    `used_num`            int         NOT NULL DEFAULT 0 COMMENT '已使用数量',
    `user_limit`          int         NOT NULL DEFAULT 1 COMMENT '每人限领数量',
    `issue_begin_time`    datetime    DEFAULT NULL COMMENT '发放开始时间',
    `issue_end_time`      datetime    DEFAULT NULL COMMENT '发放结束时间',
    `term_days`           int         NOT NULL DEFAULT 0 COMMENT '有效期天数，0表示使用固定有效期',
    `term_begin_time`     datetime    DEFAULT NULL COMMENT '有效期开始时间',
    `term_end_time`       datetime    DEFAULT NULL COMMENT '有效期结束时间',
    `status`              tinyint     NOT NULL DEFAULT 1 COMMENT '状态：1待发放 2未开始 3发放中 4已结束 5暂停',
    `create_time`         datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`         datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    KEY `idx_status_issue` (`status`, `issue_begin_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='优惠券';

CREATE TABLE IF NOT EXISTS `user_coupon`
(
    `id`              bigint   NOT NULL COMMENT '用户券id',
    `user_id`         bigint   NOT NULL COMMENT '用户id',
    `coupon_id`       bigint   NOT NULL COMMENT '优惠券id',
    `request_id`      varchar(64) DEFAULT NULL COMMENT '领券请求id，MQ消费幂等',
    `term_begin_time` datetime DEFAULT NULL COMMENT '有效期开始时间',
    `term_end_time`   datetime DEFAULT NULL COMMENT '有效期结束时间',
    `used_time`       datetime DEFAULT NULL COMMENT '使用时间',
    `status`          tinyint  NOT NULL DEFAULT 1 COMMENT '状态：1未使用 2已使用 3已过期',
    `create_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`     datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_request_id` (`request_id`),
    KEY `idx_user_status` (`user_id`, `status`),
    KEY `idx_coupon_id` (`coupon_id`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='用户优惠券';

CREATE TABLE IF NOT EXISTS `sport_order`
(
    `id`              bigint      NOT NULL COMMENT '订单id',
    `order_no`        varchar(32) NOT NULL COMMENT '订单号',
    `request_id`      varchar(64) DEFAULT NULL COMMENT '下单请求id，用于幂等',
    `user_id`         bigint      NOT NULL COMMENT '用户id',
    `total_amount`    int         NOT NULL COMMENT '商品总额，分',
    `discount_amount` int         NOT NULL DEFAULT 0 COMMENT '优惠金额，分',
    `pay_amount`      int         NOT NULL COMMENT '实付金额，分',
    `coupon_ids`      varchar(255) DEFAULT NULL COMMENT '使用的用户券id，逗号分隔',
    `status`          tinyint     NOT NULL DEFAULT 0 COMMENT '状态：0待支付 1已支付 2已取消 3已完成 4已退款',
    `pay_time`        datetime    DEFAULT NULL COMMENT '支付时间',
    `close_time`      datetime    DEFAULT NULL COMMENT '关闭时间',
    `create_time`     datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`     datetime    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_order_no` (`order_no`),
    UNIQUE KEY `uk_request_id` (`request_id`),
    KEY `idx_user_status` (`user_id`, `status`),
    KEY `idx_create_time` (`create_time`)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4 COMMENT ='运动产品订单';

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

-- ============================================================
-- 五、初始化检查
-- ============================================================
-- 1. 商品和优惠券示例数据按实际运营配置，不在这里写死。
-- 2. 赛季日期请按实际运行时间调整，否则榜单归档任务可能找不到赛季。
-- 3. 积分流水 sport_points_record 是账本；sport_board 是归档，Redis ZSet 是实时榜。
-- 4. 如果 sport_record 表已经存在，需要补列：
--    ALTER TABLE yuedong_sport.sport_record
--        ADD COLUMN raw_points INT NOT NULL DEFAULT 0 COMMENT '按规则计算出的原始积分' AFTER calories;
-- 5. 本地开发账号：admin/admin123、user/user123，生产环境请删除或改密。
