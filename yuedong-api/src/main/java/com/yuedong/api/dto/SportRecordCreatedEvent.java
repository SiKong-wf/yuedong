/*
 * 文件说明：运动记录创建事件 SportRecordCreatedEvent。
 * 所属层：yuedong-api 跨服务消息契约。
 * 被调用方：sport 服务运动记录入库后发送到 RabbitMQ，points 服务消费并按时长发放积分。
 * 依赖：Lombok Builder、java.time。
 */
package com.yuedong.api.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDate;
import java.time.LocalDateTime;

/**
 * 消费端以 {@code sport:{recordId}} 作为幂等键；{@code durationSec} 单位为秒，{@code bizDate} 为提交当日。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class SportRecordCreatedEvent {
    private String eventId;
    private Long recordId;
    private Long userId;
    private Long userSportId;
    private Integer durationSec;
    private LocalDate bizDate;
    private LocalDateTime occurredAt;
}
