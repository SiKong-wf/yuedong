/*
 * 职责：秒杀异步下单 RabbitMQ 消息载体。
 * 所属层：dto（MQ 消息契约）
 * 被谁调用：SeckillService（发送） -> SeckillOrderConsumer（消费落库与死信补偿）
 */
package com.yuedong.product.domain.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 秒杀异步下单事件消息。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class SeckillOrderMessage {
    private Long orderId;
    private Long seckillId;
    private Long productId;
    private String productName;
    private String productCover;
    private Long userId;
    private Integer quantity;
    private Integer seckillPrice;
    private Integer perUserLimit;
    private String requestId;
}
