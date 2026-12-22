/*
 * 职责：秒杀异步下单、超时延迟关单及优惠券异步领取的 RabbitMQ 拓扑配置与 JSON 消息转换器注册。
 * 所属层：config
 * 被谁调用：Spring AMQP 启动时声明；SeckillService / CouponService 发送；SeckillOrderConsumer / CouponReceiveConsumer 消费
 * 依赖：Spring AMQP、Jackson ObjectMapper
 */
package com.yuedong.product.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.amqp.core.Binding;
import org.springframework.amqp.core.BindingBuilder;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.core.TopicExchange;
import org.springframework.amqp.support.converter.Jackson2JsonMessageConverter;
import org.springframework.amqp.support.converter.MessageConverter;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * 队列路由拓扑：
 *
 * <pre>
 * 1) 下单主链路：
 *    yuedong.seckill.topic --seckill.order.create--> yuedong.seckill.order.queue
 *      --(重试耗尽/拒收)--> yuedong.seckill.dlx.topic --> yuedong.seckill.order.dlq
 * 2) 超时关单延迟链路（15 分钟 TTL）：
 *    yuedong.seckill.topic --seckill.order.delay--> yuedong.seckill.order.delay.queue
 *      --(15min 到期)--> yuedong.seckill.close.topic --> yuedong.seckill.order.close.queue
 * 3) 优惠券异步领取与死信补偿链路：
 *    yuedong.coupon.topic --coupon.receive--> yuedong.coupon.receive.queue
 *      --(重试耗尽/拒收)--> yuedong.coupon.dlx.topic --> yuedong.coupon.receive.dlq
 * </pre>
 */
@Configuration
public class RabbitConfig {

    public static final String SECKILL_EXCHANGE = "yuedong.seckill.topic";
    public static final String SECKILL_ORDER_QUEUE = "yuedong.seckill.order.queue";
    public static final String SECKILL_ORDER_KEY = "seckill.order.create";

    public static final String SECKILL_DLX_EXCHANGE = "yuedong.seckill.dlx.topic";
    public static final String SECKILL_ORDER_DLQ = "yuedong.seckill.order.dlq";
    public static final String SECKILL_ORDER_DLQ_KEY = "seckill.order.dlq";

    public static final String SECKILL_CLOSE_EXCHANGE = "yuedong.seckill.close.topic";
    public static final String SECKILL_ORDER_DELAY_QUEUE = "yuedong.seckill.order.delay.queue";
    public static final String SECKILL_ORDER_DELAY_KEY = "seckill.order.delay";
    public static final String SECKILL_ORDER_CLOSE_QUEUE = "yuedong.seckill.order.close.queue";
    public static final String SECKILL_ORDER_CLOSE_KEY = "seckill.order.close";

    public static final String COUPON_EXCHANGE = "yuedong.coupon.topic";
    public static final String COUPON_RECEIVE_QUEUE = "yuedong.coupon.receive.queue";
    public static final String COUPON_RECEIVE_KEY = "coupon.receive";

    public static final String COUPON_DLX_EXCHANGE = "yuedong.coupon.dlx.topic";
    public static final String COUPON_RECEIVE_DLQ = "yuedong.coupon.receive.dlq";
    public static final String COUPON_RECEIVE_DLQ_KEY = "coupon.receive.dlq";

    @Value("${yuedong.seckill.pay-timeout-ms:900000}")
    private long payTimeoutMs = 900_000L;

    @Bean
    public TopicExchange seckillExchange() {
        return new TopicExchange(SECKILL_EXCHANGE, true, false);
    }

    @Bean
    public TopicExchange seckillDlxExchange() {
        return new TopicExchange(SECKILL_DLX_EXCHANGE, true, false);
    }

    @Bean
    public TopicExchange seckillCloseExchange() {
        return new TopicExchange(SECKILL_CLOSE_EXCHANGE, true, false);
    }

    @Bean
    public Queue seckillOrderQueue() {
        return QueueBuilder.durable(SECKILL_ORDER_QUEUE)
                .deadLetterExchange(SECKILL_DLX_EXCHANGE)
                .deadLetterRoutingKey(SECKILL_ORDER_DLQ_KEY)
                .build();
    }

    @Bean
    public Queue seckillOrderDlq() {
        return QueueBuilder.durable(SECKILL_ORDER_DLQ).build();
    }

    @Bean
    public Queue seckillOrderDelayQueue() {
        return QueueBuilder.durable(SECKILL_ORDER_DELAY_QUEUE)
                .ttl((int) payTimeoutMs)
                .deadLetterExchange(SECKILL_CLOSE_EXCHANGE)
                .deadLetterRoutingKey(SECKILL_ORDER_CLOSE_KEY)
                .build();
    }

    @Bean
    public Queue seckillOrderCloseQueue() {
        return QueueBuilder.durable(SECKILL_ORDER_CLOSE_QUEUE).build();
    }

    @Bean
    public Binding seckillOrderBinding(Queue seckillOrderQueue, TopicExchange seckillExchange) {
        return BindingBuilder.bind(seckillOrderQueue).to(seckillExchange).with(SECKILL_ORDER_KEY);
    }

    @Bean
    public Binding seckillOrderDlqBinding(Queue seckillOrderDlq, TopicExchange seckillDlxExchange) {
        return BindingBuilder.bind(seckillOrderDlq).to(seckillDlxExchange).with(SECKILL_ORDER_DLQ_KEY);
    }

    @Bean
    public Binding seckillOrderDelayBinding(Queue seckillOrderDelayQueue, TopicExchange seckillExchange) {
        return BindingBuilder.bind(seckillOrderDelayQueue).to(seckillExchange).with(SECKILL_ORDER_DELAY_KEY);
    }

    @Bean
    public Binding seckillOrderCloseBinding(Queue seckillOrderCloseQueue, TopicExchange seckillCloseExchange) {
        return BindingBuilder.bind(seckillOrderCloseQueue).to(seckillCloseExchange).with(SECKILL_ORDER_CLOSE_KEY);
    }

    @Bean
    public TopicExchange couponExchange() {
        return new TopicExchange(COUPON_EXCHANGE, true, false);
    }

    @Bean
    public TopicExchange couponDlxExchange() {
        return new TopicExchange(COUPON_DLX_EXCHANGE, true, false);
    }

    @Bean
    public Queue couponReceiveQueue() {
        return QueueBuilder.durable(COUPON_RECEIVE_QUEUE)
                .deadLetterExchange(COUPON_DLX_EXCHANGE)
                .deadLetterRoutingKey(COUPON_RECEIVE_DLQ_KEY)
                .build();
    }

    @Bean
    public Queue couponReceiveDlq() {
        return QueueBuilder.durable(COUPON_RECEIVE_DLQ).build();
    }

    @Bean
    public Binding couponReceiveBinding(Queue couponReceiveQueue, TopicExchange couponExchange) {
        return BindingBuilder.bind(couponReceiveQueue).to(couponExchange).with(COUPON_RECEIVE_KEY);
    }

    @Bean
    public Binding couponReceiveDlqBinding(Queue couponReceiveDlq, TopicExchange couponDlxExchange) {
        return BindingBuilder.bind(couponReceiveDlq).to(couponDlxExchange).with(COUPON_RECEIVE_DLQ_KEY);
    }

    @Bean
    public MessageConverter messageConverter(ObjectMapper objectMapper) {
        return new Jackson2JsonMessageConverter(objectMapper);
    }
}
