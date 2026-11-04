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

@Configuration
public class RabbitConfig {

    public static final String SPORT_EXCHANGE = "yuedong.sport.topic";
    public static final String CREATED_QUEUE = "yuedong.points.sport.created.queue";
    public static final String INVALIDATED_QUEUE = "yuedong.points.sport.invalidated.queue";
    public static final String DLX_EXCHANGE = "yuedong.dlx.topic";
    public static final String CREATED_DLQ = "yuedong.points.sport.created.dlq";
    public static final String INVALIDATED_DLQ = "yuedong.points.sport.invalidated.dlq";
    public static final String CREATED_KEY = "sport.record.created";
    public static final String INVALIDATED_KEY = "sport.record.invalidated";

    @Bean
    public TopicExchange sportExchange() {
        return new TopicExchange(SPORT_EXCHANGE, true, false);
    }

    @Bean
    public TopicExchange dlxExchange() {
        return new TopicExchange(DLX_EXCHANGE, true, false);
    }

    @Bean
    public Queue createdQueue() {
        return QueueBuilder.durable(CREATED_QUEUE)
                .deadLetterExchange(DLX_EXCHANGE)
                .deadLetterRoutingKey(CREATED_DLQ)
                .build();
    }

    @Bean
    public Queue invalidatedQueue() {
        return QueueBuilder.durable(INVALIDATED_QUEUE)
                .deadLetterExchange(DLX_EXCHANGE)
                .deadLetterRoutingKey(INVALIDATED_DLQ)
                .build();
    }

    @Bean
    public Queue createdDlq() {
        return QueueBuilder.durable(CREATED_DLQ).build();
    }

    @Bean
    public Queue invalidatedDlq() {
        return QueueBuilder.durable(INVALIDATED_DLQ).build();
    }

    @Bean
    public Binding createdBinding(Queue createdQueue, TopicExchange sportExchange) {
        return BindingBuilder.bind(createdQueue).to(sportExchange).with(CREATED_KEY);
    }

    @Bean
    public Binding invalidatedBinding(Queue invalidatedQueue, TopicExchange sportExchange) {
        return BindingBuilder.bind(invalidatedQueue).to(sportExchange).with(INVALIDATED_KEY);
    }

    @Bean
    public Binding createdDlqBinding(Queue createdDlq, TopicExchange dlxExchange) {
        return BindingBuilder.bind(createdDlq).to(dlxExchange).with(CREATED_DLQ);
    }

    @Bean
    public Binding invalidatedDlqBinding(Queue invalidatedDlq, TopicExchange dlxExchange) {
        return BindingBuilder.bind(invalidatedDlq).to(dlxExchange).with(INVALIDATED_DLQ);
    }

    @Bean
    public MessageConverter messageConverter() {
        return new Jackson2JsonMessageConverter();
    }
}
