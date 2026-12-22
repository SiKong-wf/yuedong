/*
 * 运动事件发件箱入口。
 * 职责：把「运动记录创建/失效」事件写入 mq_outbox，由投递任务异步发送到 RabbitMQ。
 * 所属层：mq。
 * 被谁调用：SportService（提交记录、删除记录）。
 * 依赖：OutboxService、RabbitConfig 的交换机常量。
 */
package com.yuedong.sport.mq;

import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.sport.config.RabbitConfig;
import com.yuedong.sport.service.OutboxService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * 运动事件不直接调用 {@code rabbitTemplate.convertAndSend}，而是写入发件箱表并与业务数据共用调用方事务；
 * 真正投递由 {@code OutboxTask} 异步重试，直到 Broker 确认落盘，避免「记录已保存但积分丢失」。
 *
 * <p>调用方必须是 {@code @Transactional} 方法（{@code createRecord} / {@code deleteMyRecord}），
 * 否则业务与消息的原子提交前提不成立。
 */
@Component
@RequiredArgsConstructor
public class SportEventOutbox {

    /** 运动记录创建（计分）事件的 routingKey。 */
    public static final String CREATED_KEY = "sport.record.created";
    /** 运动记录失效（扣回）事件的 routingKey。 */
    public static final String INVALIDATED_KEY = "sport.record.invalidated";

    private final OutboxService outboxService;

    /**
     * 登记计分事件：后续由投递任务发出，积分服务据此写入积分流水并执行每日上限。
     */
    public void publishCreated(SportRecordCreatedEvent event) {
        outboxService.append(RabbitConfig.SPORT_EXCHANGE, CREATED_KEY, event.getEventId(), event);
    }

    /**
     * 登记失效事件：后续由投递任务发出，积分服务据此扣回该记录已发放的积分。
     */
    public void publishInvalidated(SportRecordInvalidatedEvent event) {
        outboxService.append(RabbitConfig.SPORT_EXCHANGE, INVALIDATED_KEY, event.getEventId(), event);
    }
}
