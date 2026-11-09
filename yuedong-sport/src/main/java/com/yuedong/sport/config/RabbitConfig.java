/**
 * 文件说明：RabbitMQ 配置（config 层）。
 * 职责：声明运动事件使用的 Topic 交换机，并指定 JSON 消息转换器。
 * 被谁调用：SportEventPublisher 发送事件时使用；交换机与积分服务共用同一名称。
 * 依赖：Spring AMQP、Jackson。
 */
package com.yuedong.sport.config;

import org.springframework.amqp.core.TopicExchange;
import org.springframework.amqp.support.converter.Jackson2JsonMessageConverter;
import org.springframework.amqp.support.converter.MessageConverter;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * RabbitMQ 配置。
 * 交换机名必须与 yuedong-points 中的声明一致，双方谁先启动都能幂等声明同一个交换机。
 */
@Configuration
public class RabbitConfig {

    /** 运动事件 Topic 交换机，积分服务按 routingKey 绑定队列消费。 */
    public static final String SPORT_EXCHANGE = "yuedong.sport.topic";

    /** 声明持久化、不自动删除的 Topic 交换机，避免服务重启后事件路由丢失。 */
    @Bean
    public TopicExchange sportExchange() {
        return new TopicExchange(SPORT_EXCHANGE, true, false);
    }

    /**
     * 使用 JSON 序列化事件对象。
     * 消费端依赖同样的消息格式，因此不要随意改为 JDK 序列化。
     */
    @Bean
    public MessageConverter messageConverter() {
        return new Jackson2JsonMessageConverter();
    }
}
