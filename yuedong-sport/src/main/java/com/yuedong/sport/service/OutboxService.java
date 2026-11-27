/*
 * 事务发件箱写入服务。
 * 职责：把「要发的消息」以 JSON 形式写入 mq_outbox，与业务数据共用调用方的事务。
 * 所属层：service。
 * 被谁调用：SportEventOutbox（运动记录创建/失效事件）。
 * 依赖：MqOutboxMapper、Jackson ObjectMapper。
 */
package com.yuedong.sport.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.yuedong.sport.domain.entity.MqOutbox;
import com.yuedong.sport.mapper.MqOutboxMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

/**
 * 发件箱写入。
 *
 * <p>关键约束：本类**不开事务**，由调用方（{@code SportService.createRecord} /
 * {@code deleteMyRecord}）的 {@code @Transactional} 覆盖，保证业务数据与消息同生共死。
 * 如果这里自己开事务，插入会先提交，失去「一起成功、一起失败」的意义。
 *
 * <p>写入只做落库，不做任何网络调用——发送由 {@code OutboxTask} 异步完成。
 */
@Service
@RequiredArgsConstructor
public class OutboxService {

    private final MqOutboxMapper outboxMapper;
    private final ObjectMapper objectMapper;

    /**
     * 追加一条待发消息。
     *
     * @param exchange   目标交换机
     * @param routingKey 路由键
     * @param eventId    事件唯一 id（同时作为 uk_event 的去重依据）
     * @param event      事件对象，序列化为 JSON 存入 payload
     */
    public void append(String exchange, String routingKey, String eventId, Object event) {
        MqOutbox row = new MqOutbox();
        row.setEventId(eventId);
        row.setExchange(exchange);
        row.setRoutingKey(routingKey);
        row.setPayload(toJson(event));
        row.setStatus(MqOutbox.STATUS_PENDING);
        row.setRetryCount(0);
        outboxMapper.insert(row);
    }

    /**
     * 序列化失败属于编程错误（事件对象不可序列化），直接抛出中断业务，不写库。
     */
    private String toJson(Object event) {
        try {
            return objectMapper.writeValueAsString(event);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("事件序列化失败：" + event.getClass().getSimpleName(), e);
        }
    }
}
