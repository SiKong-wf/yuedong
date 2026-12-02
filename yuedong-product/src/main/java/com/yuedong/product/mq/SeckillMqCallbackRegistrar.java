/*
 * 职责：注册 RabbitMQ Publisher Confirm / Return 回调，在 Broker 拒收或路由失败时补偿回滚 Redis 预扣库存。
 * 所属层：mq（发送可靠性回调）
 * 被谁调用：Spring 容器启动后自动装配；SeckillService 通过 CORRELATION_PREFIX 关联订单上下文
 * 依赖：RabbitTemplate、SeckillCacheService
 */
package com.yuedong.product.mq;

import com.yuedong.product.service.SeckillCacheService;
import com.yuedong.product.service.SeckillCacheService.MqPendingContext;
import jakarta.annotation.PostConstruct;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.ReturnedMessage;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;

/**
 * 秒杀 MQ 发送确认与退回补偿注册器。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class SeckillMqCallbackRegistrar {

    public static final String ORDER_CORRELATION_PREFIX = "order:";

    private final RabbitTemplate rabbitTemplate;
    private final SeckillCacheService seckillCacheService;

    @PostConstruct
    public void init() {
        rabbitTemplate.setConfirmCallback(this::onConfirm);
        rabbitTemplate.setReturnsCallback(this::onReturned);
    }

    public void onConfirm(CorrelationData correlationData, boolean ack, String cause) {
        Long orderId = parseOrderId(correlationData == null ? null : correlationData.getId());
        if (orderId == null) {
            return;
        }
        MqPendingContext ctx = seckillCacheService.consumeMqPending(orderId);
        if (ack) {
            return;
        }
        log.error("秒杀订单消息 Confirm ack=false，触发 Redis 补偿：orderId={}, cause={}", orderId, cause);
        if (ctx != null) {
            seckillCacheService.rollback(ctx.getSeckillId(), ctx.getUserId(), ctx.getQuantity());
        }
        seckillCacheService.markOrderFailed(orderId, "下单排队投递失败，名额已释放");
    }

    public void onReturned(ReturnedMessage returned) {
        if (returned == null || returned.getMessage() == null) {
            return;
        }
        Object header = returned.getMessage().getMessageProperties()
                .getHeader("spring_returned_message_correlation");
        Long orderId = parseOrderId(header == null ? null : String.valueOf(header));
        if (orderId == null) {
            return;
        }
        log.error("秒杀订单消息路由退回（Return），触发 Redis 补偿：orderId={}, replyText={}, routingKey={}",
                orderId, returned.getReplyText(), returned.getRoutingKey());
        MqPendingContext ctx = seckillCacheService.consumeMqPending(orderId);
        if (ctx != null) {
            seckillCacheService.rollback(ctx.getSeckillId(), ctx.getUserId(), ctx.getQuantity());
        }
        seckillCacheService.markOrderFailed(orderId, "下单路由异常，名额已释放");
    }

    private Long parseOrderId(String correlationId) {
        if (!StringUtils.hasText(correlationId) || !correlationId.startsWith(ORDER_CORRELATION_PREFIX)) {
            return null;
        }
        try {
            return Long.valueOf(correlationId.substring(ORDER_CORRELATION_PREFIX.length()));
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
