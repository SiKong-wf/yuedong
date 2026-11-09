/*
 * 运动记录事件消费者。
 * 职责：监听积分服务的创建/失效队列，把事件转交给 PointsService 处理积分入账与扣回。
 * 所属层：listener（MQ）。
 * 被谁调用：Spring AMQP 监听容器（消息来自 yuedong-sport 的 SportEventPublisher）。
 * 依赖：RabbitConfig 队列常量、PointsService。
 */
package com.yuedong.points.mq;

import com.yuedong.api.dto.SportRecordCreatedEvent;
import com.yuedong.api.dto.SportRecordInvalidatedEvent;
import com.yuedong.points.config.RabbitConfig;
import com.yuedong.points.service.PointsService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

/**
 * 运动事件监听器，只做日志与委派，不含业务逻辑。
 *
 * <p>可靠性约束：监听方法抛异常会触发 Spring AMQP 重试（3 次、指数退避），
 * 重试耗尽且 {@code default-requeue-rejected=false} 时消息转入对应死信队列，
 * 不会被无限重回队列；因此业务层必须保持幂等，重复投递不会重复加分。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class PointsMqListener {

    private final PointsService pointsService;

    /**
     * 消费「运动记录创建」事件，进入积分加分流程。
     */
    @RabbitListener(queues = RabbitConfig.CREATED_QUEUE)
    public void onSportRecordCreated(SportRecordCreatedEvent event) {
        log.info("收到运动记录积分事件：{}", event);
        pointsService.handleCreated(event);
    }

    /**
     * 消费「运动记录失效」事件（删除/审核驳回等），进入积分扣回流程。
     */
    @RabbitListener(queues = RabbitConfig.INVALIDATED_QUEUE)
    public void onSportRecordInvalidated(SportRecordInvalidatedEvent event) {
        log.info("收到运动记录失效事件：{}", event);
        pointsService.handleInvalidated(event);
    }
}
