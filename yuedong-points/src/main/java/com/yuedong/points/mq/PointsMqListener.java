package com.yuedong.points.mq;

import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.points.config.RabbitConfig;
import com.yuedong.points.service.PointsService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

@Slf4j
@Component
@RequiredArgsConstructor
public class PointsMqListener {

    private final PointsService pointsService;

    @RabbitListener(queues = RabbitConfig.CREATED_QUEUE)
    public void onSportRecordCreated(SportRecordCreatedEvent event) {
        log.info("收到运动记录积分事件：{}", event);
        pointsService.handleCreated(event);
    }

    @RabbitListener(queues = RabbitConfig.INVALIDATED_QUEUE)
    public void onSportRecordInvalidated(SportRecordInvalidatedEvent event) {
        log.info("收到运动记录失效事件：{}", event);
        pointsService.handleInvalidated(event);
    }
}
