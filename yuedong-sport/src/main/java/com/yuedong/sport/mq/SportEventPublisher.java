/**
 * 文件说明：运动事件发送器（mq 层）。
 * 职责：把运动记录创建/失效事件投递到 RabbitMQ，供积分服务消费。
 * 被谁调用：SportService.createRecord、SportService.audit。
 * 依赖：RabbitTemplate、RabbitConfig（交换机与消息转换器）、yuedong-api 事件 DTO。
 */
package com.yuedong.sport.mq;

import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.sport.config.RabbitConfig;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

/**
 * 运动事件发送器。
 * 关键约束：发送动作绑定到事务的 afterCommit 阶段，保证数据库已提交才投递事件；
 * 发送异常只记录日志、不向外抛，避免影响主流程（代价是极端情况下事件可能丢失，无重试补偿）。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class SportEventPublisher {

    /** 运动记录创建（计分）事件的 routingKey。 */
    public static final String CREATED_KEY = "sport.record.created";
    /** 运动记录失效（扣回）事件的 routingKey。 */
    public static final String INVALIDATED_KEY = "sport.record.invalidated";

    private final RabbitTemplate rabbitTemplate;

    /**
     * 发布计分事件：积分服务据此写入积分流水并执行每日上限。
     */
    public void publishCreated(SportRecordCreatedEvent event) {
        publish(CREATED_KEY, event);
    }

    /**
     * 发布失效事件：积分服务据此扣回该记录已发放的积分。
     */
    public void publishInvalidated(SportRecordInvalidatedEvent event) {
        publish(INVALIDATED_KEY, event);
    }

    /**
     * 统一发送入口：存在活动事务时注册同步回调，提交后再发送；否则立即发送。
     */
    private void publish(String routingKey, Object event) {
        Runnable task = () -> {
            try {
                rabbitTemplate.convertAndSend(RabbitConfig.SPORT_EXCHANGE, routingKey, event);
                log.info("发送运动事件，routingKey={}, event={}", routingKey, event);
            } catch (Exception e) {
                // 事件发送失败不阻断业务，仅记录便于排查
                log.error("发送运动事件失败，routingKey={}, event={}", routingKey, event, e);
            }
        };
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    task.run();
                }
            });
        } else {
            task.run();
        }
    }
}
