/*
 * 事务发件箱实体。
 * 职责：映射 mq_outbox 表，承载「与业务数据同事务落库、随后异步投递」的消息。
 * 所属层：entity。
 * 被谁调用：OutboxService（写入）、OutboxTask（扫描投递与清理）、MqOutboxMapper。
 * 依赖：MySQL 表 mq_outbox（uk_event 唯一索引）。
 */
package com.yuedong.sport.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 状态机：0 待发、3 发送中、1 已发、2 失败；claimToken 标识认领实例；
 * nextRetryAt 既表示下次可重试时间，也作为「发送中」的租约到期回收时间。
 *
 * <p>payload 存 JSON 文本而非序列化对象：发件箱只负责搬运，不关心消息结构，
 * 便于不同事件共用一张表与人工排查。
 */
@Data
@TableName("mq_outbox")
public class MqOutbox {

    /** 待发送。 */
    public static final int STATUS_PENDING = 0;
    /** 已被某个实例认领、正在等待 Broker 确认。 */
    public static final int STATUS_SENDING = 3;
    /** Broker 已确认落盘。 */
    public static final int STATUS_SENT = 1;
    /** 重试超限，需人工介入。 */
    public static final int STATUS_FAILED = 2;

    @TableId(type = IdType.AUTO)
    private Long id;
    private String eventId;
    private String claimToken;
    private String exchange;
    private String routingKey;
    private String payload;
    private Integer status;
    private Integer retryCount;
    private LocalDateTime nextRetryAt;
    private LocalDateTime sentAt;
    private String lastError;
    private LocalDateTime createTime;
}
