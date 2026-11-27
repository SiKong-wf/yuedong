-- ============================================================
-- 事务发件箱建表（一次性执行）
-- 适用：已按旧版建库的本地/测试环境
-- 背景：运动服务写库成功后直接发 MQ，发送失败只记日志，导致「运动记录已保存但积分永远不到账」。
--       改为 Outbox：待发消息与业务数据同事务落库，由投递任务扫描后发送，
--       并以 publisher confirm 的 ack（durable 队列 + 持久化消息下代表已落盘）作为「已发送」的依据。
-- 注意：重复执行会因表已存在而报错，请只执行一次。
-- ============================================================

SET NAMES utf8mb4;

USE `yuedong_sport`;

CREATE TABLE `mq_outbox`
(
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
