/*
 * 职责：注册 RabbitMQ Publisher Confirm / Return 回调，按关联前缀分别把秒杀下单（order:）与优惠券领取（coupon:）
 * 的发送失败/路由退回路由到对应缓存服务，触发 Redis 反向补偿。
 * 所属层：mq（发送可靠性回调）
 * 被谁调用：Spring 容器启动后自动装配；SeckillService 与 CouponService 分别通过 CORRELATION_PREFIX 关联上下文
 * 依赖：RabbitTemplate、SeckillCacheService、CouponCacheService
 */
package com.yuedong.product.mq;

import com.yuedong.product.service.PurchaseLedger;
import jakarta.annotation.PostConstruct;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.ReturnedMessage;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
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
    private final PurchaseLedger ledger;

    public SeckillMqCallbackRegistrar(RabbitTemplate rabbitTemplate, PurchaseLedger ledger) {
        this.rabbitTemplate = rabbitTemplate;
        this.ledger = ledger;
    }

    @PostConstruct
    public void init() {
        rabbitTemplate.setConfirmCallback(this::onConfirm);
        rabbitTemplate.setReturnsCallback(this::onReturned);
    }

    public void onConfirm(CorrelationData data, boolean ack, String cause) {
        if (data == null) return;
        if (!ack || data.getReturned() != null) fail(data.getId(), "消息投递失败");
    }

    public void onReturned(ReturnedMessage returned) {
        if (returned == null || returned.getMessage() == null) return;
        Object header = returned.getMessage().getMessageProperties().getHeader("spring_returned_message_correlation");
        if (header != null) fail(header.toString(), "消息无法路由");
    }

    private void fail(String correlationId, String reason) {
        Long id = parseId(correlationId, ORDER_CORRELATION_PREFIX);
        if (id == null) id = parseId(correlationId, COUPON_CORRELATION_PREFIX);
        if (id != null) ledger.fail(id, reason);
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
