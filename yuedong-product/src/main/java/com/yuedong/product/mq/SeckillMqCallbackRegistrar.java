/*
 * 职责：注册 RabbitMQ Publisher Confirm / Return 回调，按关联前缀分别把秒杀下单（order:）与优惠券领取（coupon:）
 * 的发送失败/路由退回路由到对应缓存服务，触发 Redis 反向补偿。
 * 所属层：mq（发送可靠性回调）
 * 被谁调用：Spring 容器启动后自动装配；SeckillService 与 CouponService 分别通过 CORRELATION_PREFIX 关联上下文
 * 依赖：RabbitTemplate、SeckillCacheService、CouponCacheService
 */
package com.yuedong.product.mq;

import com.yuedong.product.service.CouponCacheService;
import com.yuedong.product.service.SeckillCacheService;
import com.yuedong.product.service.SeckillCacheService.MqPendingContext;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.ReturnedMessage;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;

/**
 * 统一 RabbitMQ 发送确认与退回补偿注册器（RabbitTemplate 仅支持单组全局回调）。
 */
@Slf4j
@Component
public class SeckillMqCallbackRegistrar {

    public static final String ORDER_CORRELATION_PREFIX = "order:";
    public static final String COUPON_CORRELATION_PREFIX = "coupon:";

    private final RabbitTemplate rabbitTemplate;
    private final SeckillCacheService seckillCacheService;
    private final CouponCacheService couponCacheService;

    public SeckillMqCallbackRegistrar(RabbitTemplate rabbitTemplate, SeckillCacheService seckillCacheService) {
        this(rabbitTemplate, seckillCacheService, null);
    }

    @Autowired
    public SeckillMqCallbackRegistrar(
            RabbitTemplate rabbitTemplate,
            SeckillCacheService seckillCacheService,
            CouponCacheService couponCacheService) {
        this.rabbitTemplate = rabbitTemplate;
        this.seckillCacheService = seckillCacheService;
        this.couponCacheService = couponCacheService;
    }

    @PostConstruct
    public void init() {
        rabbitTemplate.setConfirmCallback(this::onConfirm);
        rabbitTemplate.setReturnsCallback(this::onReturned);
    }

    public void onConfirm(CorrelationData correlationData, boolean ack, String cause) {
        String correlationId = correlationData == null ? null : correlationData.getId();
        Long orderId = parseId(correlationId, ORDER_CORRELATION_PREFIX);
        if (orderId != null) {
            MqPendingContext ctx = seckillCacheService.consumeMqPending(orderId);
            if (ack) {
                return;
            }
            log.error("秒杀订单消息 Confirm ack=false，触发 Redis 补偿：orderId={}, cause={}", orderId, cause);
            if (ctx != null) {
                seckillCacheService.rollback(ctx.getSeckillId(), ctx.getUserId(), ctx.getQuantity());
            }
            seckillCacheService.markOrderFailed(orderId, "下单排队投递失败，名额已释放");
            return;
        }

        Long userCouponId = parseId(correlationId, COUPON_CORRELATION_PREFIX);
        if (userCouponId != null && couponCacheService != null) {
            CouponCacheService.MqPendingContext ctx = couponCacheService.consumeMqPending(userCouponId);
            if (ack) {
                return;
            }
            log.error("优惠券领取消息 Confirm ack=false，触发 Redis 补偿：userCouponId={}, cause={}", userCouponId, cause);
            if (ctx != null) {
                couponCacheService.rollback(ctx.getCouponId(), ctx.getUserId());
            }
        }
    }

    public void onReturned(ReturnedMessage returned) {
        if (returned == null || returned.getMessage() == null) {
            return;
        }
        Object header = returned.getMessage().getMessageProperties()
                .getHeader("spring_returned_message_correlation");
        String correlationId = header == null ? null : String.valueOf(header);

        Long orderId = parseId(correlationId, ORDER_CORRELATION_PREFIX);
        if (orderId != null) {
            log.error("秒杀订单消息路由退回（Return），触发 Redis 补偿：orderId={}, replyText={}, routingKey={}",
                    orderId, returned.getReplyText(), returned.getRoutingKey());
            MqPendingContext ctx = seckillCacheService.consumeMqPending(orderId);
            if (ctx != null) {
                seckillCacheService.rollback(ctx.getSeckillId(), ctx.getUserId(), ctx.getQuantity());
            }
            seckillCacheService.markOrderFailed(orderId, "下单路由异常，名额已释放");
            return;
        }

        Long userCouponId = parseId(correlationId, COUPON_CORRELATION_PREFIX);
        if (userCouponId != null && couponCacheService != null) {
            log.error("优惠券领取消息路由退回（Return），触发 Redis 补偿：userCouponId={}, replyText={}, routingKey={}",
                    userCouponId, returned.getReplyText(), returned.getRoutingKey());
            CouponCacheService.MqPendingContext ctx = couponCacheService.consumeMqPending(userCouponId);
            if (ctx != null) {
                couponCacheService.rollback(ctx.getCouponId(), ctx.getUserId());
            }
        }
    }

    private Long parseId(String correlationId, String prefix) {
        if (!StringUtils.hasText(correlationId) || !correlationId.startsWith(prefix)) {
            return null;
        }
        try {
            return Long.valueOf(correlationId.substring(prefix.length()));
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
