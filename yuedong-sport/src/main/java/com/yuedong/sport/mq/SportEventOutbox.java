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
 * 运动事件的落库入口。
 *
 * <p>与旧实现的关键区别：**不再直接调用 {@code rabbitTemplate.convertAndSend}**。
 * 以前是在事务提交后发送，发送失败只记一行日志，导致「运动记录已保存、积分永远不到账」且无人知晓。
 * 现在只把消息写进发件箱表，与业务数据共用调用方事务；真正发送由 {@code OutboxTask} 负责，
 * 发不出去就留在表里重试，直到 Broker 确认落盘。
 *
 * <p>因此调用方必须是事务方法（{@code createRecord} / {@code deleteMyRecord} 均为
 * {@code @Transactional}），否则「业务与消息同生共死」的前提不成立。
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
