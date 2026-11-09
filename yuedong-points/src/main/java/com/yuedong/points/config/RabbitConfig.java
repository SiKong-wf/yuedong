/*
 * RabbitMQ 拓扑配置（运动记录事件）。
 * 职责：声明运动服务事件的交换机、积分消费队列、死信交换机与死信队列，以及 JSON 消息转换器。
 * 所属层：config（listener 基础设施）。
 * 被谁调用：Spring AMQP 启动时自动声明；PointsMqListener 通过队列常量绑定消费。
 * 依赖：yuedong-sport 生产者（SportEventPublisher 使用同一交换机与 routing key，常量必须保持一致）。
 */
package com.yuedong.points.config;

import org.springframework.amqp.core.Binding;
import org.springframework.amqp.core.BindingBuilder;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.core.TopicExchange;
import org.springframework.amqp.support.converter.Jackson2JsonMessageConverter;
import org.springframework.amqp.support.converter.MessageConverter;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * 运动记录事件的 RabbitMQ 拓扑。
 *
 * <p>拓扑结构：
 * <pre>
 * yuedong.sport.topic --sport.record.created--> yuedong.points.sport.created.queue
 *                     --sport.record.invalidated--> yuedong.points.sport.invalidated.queue
 * 消费队列 --(重试耗尽 / 拒收)--> yuedong.dlx.topic --> yuedong.points.sport.*.dlq
 * </pre>
 *
 * <p>关键约束：交换机名、队列名、routing key 必须与 yuedong-sport 端的声明完全一致，
 * 否则消息无法路由；死信路由键复用死信队列名，需与 DLQ 的绑定键保持一致。
 * 消费重试次数由 application.yml 中 {@code spring.rabbitmq.listener.simple.retry} 控制，
 * {@code default-requeue-rejected=false} 保证重试耗尽后进入死信队列而不是无限重回队列。
 */
@Configuration
public class RabbitConfig {

    // 主业务交换机：运动服务发布事件使用；下面两组队列路由键分别对应「记录创建加分」与「记录失效扣分」。
    public static final String SPORT_EXCHANGE = "yuedong.sport.topic";
    public static final String CREATED_QUEUE = "yuedong.points.sport.created.queue";
    public static final String INVALIDATED_QUEUE = "yuedong.points.sport.invalidated.queue";
    public static final String DLX_EXCHANGE = "yuedong.dlx.topic";
    public static final String CREATED_DLQ = "yuedong.points.sport.created.dlq";
    public static final String INVALIDATED_DLQ = "yuedong.points.sport.invalidated.dlq";
    public static final String CREATED_KEY = "sport.record.created";
    public static final String INVALIDATED_KEY = "sport.record.invalidated";

    /**
     * 声明主业务交换机（持久化、非自动删除）。
     */
    @Bean
    public TopicExchange sportExchange() {
        return new TopicExchange(SPORT_EXCHANGE, true, false);
    }

    /**
     * 声明死信交换机，接收重试耗尽后被拒收的消息。
     */
    @Bean
    public TopicExchange dlxExchange() {
        return new TopicExchange(DLX_EXCHANGE, true, false);
    }

    /**
     * 运动记录创建事件队列，绑定死信参数：消费失败最终转入创建事件 DLQ。
     */
    @Bean
    public Queue createdQueue() {
        return QueueBuilder.durable(CREATED_QUEUE)
                .deadLetterExchange(DLX_EXCHANGE)
                .deadLetterRoutingKey(CREATED_DLQ)
                .build();
    }

    /**
     * 运动记录失效事件队列，同样配置死信转发。
     */
    @Bean
    public Queue invalidatedQueue() {
        return QueueBuilder.durable(INVALIDATED_QUEUE)
                .deadLetterExchange(DLX_EXCHANGE)
                .deadLetterRoutingKey(INVALIDATED_DLQ)
                .build();
    }

    /**
     * 创建事件死信队列，仅用于人工排查与补偿，本服务不再消费。
     */
    @Bean
    public Queue createdDlq() {
        return QueueBuilder.durable(CREATED_DLQ).build();
    }

    /**
     * 失效事件死信队列，仅用于人工排查与补偿。
     */
    @Bean
    public Queue invalidatedDlq() {
        return QueueBuilder.durable(INVALIDATED_DLQ).build();
    }

    /**
     * 将创建事件队列按 routing key 绑定到主交换机。
     */
    @Bean
    public Binding createdBinding(Queue createdQueue, TopicExchange sportExchange) {
        return BindingBuilder.bind(createdQueue).to(sportExchange).with(CREATED_KEY);
    }

    /**
     * 将失效事件队列按 routing key 绑定到主交换机。
     */
    @Bean
    public Binding invalidatedBinding(Queue invalidatedQueue, TopicExchange sportExchange) {
        return BindingBuilder.bind(invalidatedQueue).to(sportExchange).with(INVALIDATED_KEY);
    }

    /**
     * 将创建事件死信队列绑定到死信交换机。
     */
    @Bean
    public Binding createdDlqBinding(Queue createdDlq, TopicExchange dlxExchange) {
        return BindingBuilder.bind(createdDlq).to(dlxExchange).with(CREATED_DLQ);
    }

    /**
     * 将失效事件死信队列绑定到死信交换机。
     */
    @Bean
    public Binding invalidatedDlqBinding(Queue invalidatedDlq, TopicExchange dlxExchange) {
        return BindingBuilder.bind(invalidatedDlq).to(dlxExchange).with(INVALIDATED_DLQ);
    }

    /**
     * JSON 消息转换器，使监听方法可直接以事件 DTO 作为入参。
     */
    @Bean
    public MessageConverter messageConverter() {
        return new Jackson2JsonMessageConverter();
    }
}
