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
 * 待投递消息。
 *
 * <p>字段说明：eventId 事件唯一 id；exchange/routingKey 投递目标；payload 消息体 JSON；
 * status 状态机（0 待发、3 发送中、1 已发、2 失败）；retryCount 重试次数；
 * nextRetryAt 下次可发送时间，同时用于「发送中」的租约到期回收；sentAt Broker 确认落盘的时间。
 *
 * <p>为什么 payload 存字符串而不是序列化对象：发件箱只负责搬运，不关心消息结构；
 * 存 JSON 文本可以让不同事件类型共用一张表，也便于人工排查。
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
