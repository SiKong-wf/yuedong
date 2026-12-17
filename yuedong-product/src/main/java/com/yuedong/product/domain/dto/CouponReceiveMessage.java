/*
 * 职责：异步领券 RabbitMQ 消息体，携带发消息前预生成的雪花主键与固化后的券有效期。
 * 所属层：dto（MQ 消息契约）
 * 被谁调用：CouponService 发送；CouponReceiveConsumer 消费与死信补偿
 */
package com.yuedong.product.domain.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

/**
 * 优惠券异步领取消息。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CouponReceiveMessage {
    private Long userCouponId;
    private Long couponId;
    private Long userId;
    private String requestId;
    private LocalDateTime termBeginTime;
    private LocalDateTime termEndTime;
}
