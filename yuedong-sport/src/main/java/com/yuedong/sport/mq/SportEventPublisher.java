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

@Slf4j
@Component
@RequiredArgsConstructor
public class SportEventPublisher {

    public static final String CREATED_KEY = "sport.record.created";
    public static final String INVALIDATED_KEY = "sport.record.invalidated";

    private final RabbitTemplate rabbitTemplate;

    public void publishCreated(SportRecordCreatedEvent event) {
        publish(CREATED_KEY, event);
    }

    public void publishInvalidated(SportRecordInvalidatedEvent event) {
        publish(INVALIDATED_KEY, event);
    }

    private void publish(String routingKey, Object event) {
        Runnable task = () -> {
            try {
                rabbitTemplate.convertAndSend(RabbitConfig.SPORT_EXCHANGE, routingKey, event);
                log.info("发送运动事件，routingKey={}, event={}", routingKey, event);
            } catch (Exception e) {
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
